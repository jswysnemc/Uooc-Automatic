"""
UOOC自动刷课脚本 - 单文件优化版
功能：自动观看UOOC平台的课程视频
原理：通过不断上传观看进度，监测服务器返回的finished字段判断是否完成
"""

import sys
import os
import time
import json
import traceback
from typing import Dict, List, Optional, Any

import requests


# ==================== 配置常量 ====================

# API 接口
API_URLS = {
    'course_list': 'http://www.uooc.net.cn/home/course/list?page=1&type=learn',
    'catalog_list': 'http://www.uooc.net.cn/home/learn/getCatalogList?cid=%s&hidemsg=true&show=',
    'unit_learn': 'http://www.uooc.net.cn/home/learn/getUnitLearn?catalog_id=%s&chapter_id=%s&cid=%s&hidemsg=true&section_id=%s&show=&subsection_id=%s',
    'mark_video': 'http://www.uooc.net.cn/home/learn/markVideoLearn/'
}

# HTTP 请求头
DEFAULT_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/81.0.4044.138 Safari/537.36',
    'Accept-Language': 'zh-CN,zh-TW;q=0.9,zh;q=0.8,en-US;q=0.7,en;q=0.6,ja;q=0.5',
    'Accept': 'application/json, text/plain, */*',
    'Content-type': 'application/x-www-form-urlencoded;charset=UTF-8',
    'Connection': 'keep-alive',
    'Referer': 'http://www.uooc.net.cn/home/learn/index'
}

# 视频URL字段候选（兼容API的各种拼写）
VIDEO_URL_FIELDS = ['video_url', 'vvideo_url', 'videeo_url', 'viideo_url', 
                   'videoo_url', 'video_uurl', 'video__url', 'viddeo_url']

# 视频时长字段候选
VIDEO_LENGTH_FIELDS = ['video_length', 'duration', 'length', 'time_length', 'video_time']

# 播放进度配置
PROGRESS_UPDATE_INTERVAL = 60  # 秒，进度更新间隔
PROGRESS_INCREMENT = 120  # 秒，每次进度增量（2分钟）
DEFAULT_VIDEO_LENGTH = 600  # 秒，默认视频长度
MAX_RETRIES = 100  # 最大重试次数

# 刷课轮次配置
MAX_STUCK_ROUNDS = 3  # 课程最大连续无进展次数
ROUND_INTERVAL = 10  # 秒，轮次间隔

# 其他配置
COOKIE_FILE = 'cookies.txt'
DEFAULT_NETWORK = 1  # 默认网络线路
DEFAULT_SOURCE = 1  # 默认播放源
SEPARATOR_LINE = "=" * 80


# ==================== 核心类 ====================

class BaseAPI:
    """API请求基类"""

    def __init__(self, cookie: str):
        """初始化API基类"""
        self.headers = DEFAULT_HEADERS.copy()
        self.headers['Cookie'] = cookie

    def send_request(self, url: str) -> Dict[str, Any]:
        """发送HTTP GET请求"""
        session = requests.Session()
        session.headers = self.headers
        res = session.get(url)
        assert res.status_code == 200, f"网页返回状态码异常: {res.status_code}"
        return json.loads(res.text)


class CourseManager(BaseAPI):
    """课程管理类"""

    def __init__(self, cookie: str):
        super().__init__(cookie)
        self.url = API_URLS['course_list']

    def get_all_courses(self) -> List[Dict[str, Any]]:
        """获取所有课程列表"""
        try:
            res = self.send_request(self.url)
            courses = []
            for index, course_data in enumerate(res['data']['data']):
                course_info = {
                    'id': course_data['id'],
                    'name': course_data['parent_name'],
                    'index': index
                }
                courses.append(course_info)
                print(f"课程 {index}: {course_data['parent_name']} (ID: {course_data['id']})")
            return courses
        except Exception as e:
            print(f"获取课程列表失败: {e}")
            traceback.print_exc()
            return []


class CatalogManager(BaseAPI):
    """课程目录管理类"""

    def __init__(self, cookie: str, course_id: int):
        super().__init__(cookie)
        self.course_id = course_id
        self.url = API_URLS['catalog_list'] % course_id

    def get_available_catalog(self) -> Dict[int, Dict]:
        """获取可用的课程目录（未完成且非测验的内容）"""
        try:
            res = self.send_request(self.url)
            catalog = {self.course_id: {}}
            
            # 按章节顺序排序
            sorted_chapters = sorted(res['data'], key=lambda x: x.get('id', 0))
            
            for chapter in sorted_chapters:
                if self._is_available_item(chapter):
                    catalog[self.course_id][chapter['id']] = {}
                    self._process_sections(chapter['children'], catalog[self.course_id][chapter['id']])
            
            return catalog
        except Exception as e:
            print(f"获取课程目录失败: {e}")
            traceback.print_exc()
            return {}

    @staticmethod
    def _is_available_item(item: Dict) -> bool:
        """检查目录项是否可用（已开放且未完成且非测验）"""
        return (item['status'] != "0" and 
                item['finished'] == 0 and 
                item['task_id'] == 0)

    def _process_sections(self, sections: List[Dict], chapter_dict: Dict):
        """处理章节下的小节"""
        sorted_sections = sorted(sections, key=lambda x: x.get('id', 0))
        
        for section in sorted_sections:
            if self._is_available_item(section):
                subsections = section.get('children', [])
                if subsections:
                    # 有二级目录
                    chapter_dict[section['id']] = {}
                    self._process_subsections(subsections, chapter_dict[section['id']])
                else:
                    # 无二级目录
                    chapter_dict[section['id']] = []

    def _process_subsections(self, subsections: List[Dict], section_dict: Dict):
        """处理小节下的子节"""
        sorted_subsections = sorted(subsections, key=lambda x: x.get('id', 0))
        
        for subsection in sorted_subsections:
            if self._is_available_item(subsection):
                section_dict[subsection['id']] = []


class VideoManager(BaseAPI):
    """视频资源管理类"""

    def __init__(self, cookie: str, catalog: Dict):
        super().__init__(cookie)
        self.catalog = catalog

    def populate_video_info(self) -> Dict:
        """填充目录中的视频信息"""
        try:
            for course_id in self.catalog:
                for chapter_id in sorted(self.catalog[course_id].keys()):
                    for section_id in sorted(self.catalog[course_id][chapter_id].keys()):
                        content = self.catalog[course_id][chapter_id][section_id]
                        
                        if isinstance(content, dict):
                            # 有二级目录
                            self._process_subsection_videos(course_id, chapter_id, section_id, content)
                        else:
                            # 无二级目录
                            self._process_section_videos(course_id, chapter_id, section_id)
        except Exception as e:
            print(f"获取视频信息失败: {e}")
            traceback.print_exc()
        
        return self.catalog

    def _process_subsection_videos(self, course_id: int, chapter_id: int, 
                                   section_id: int, subsections: Dict):
        """处理有二级目录的视频"""
        for subsection_id in sorted(subsections.keys()):
            try:
                url = API_URLS['unit_learn'] % (subsection_id, chapter_id, 
                                                course_id, section_id, subsection_id)
                res = self.send_request(url)
                
                for video in res['data']:
                    video_info = self._extract_video_info(video)
                    if video_info:
                        self.catalog[course_id][chapter_id][section_id][subsection_id].append(video_info)
            except Exception as e:
                print(f"获取子节视频信息失败: {e}")
                traceback.print_exc()

    def _process_section_videos(self, course_id: int, chapter_id: int, section_id: int):
        """处理无二级目录的视频"""
        try:
            # 没有二级目录，去掉subsection_id参数
            url = API_URLS['unit_learn'].split('&subsection_id')[0] % (
                section_id, chapter_id, course_id, section_id
            )
            res = self.send_request(url)
            
            for video in res['data']:
                video_info = self._extract_video_info(video)
                if video_info:
                    self.catalog[course_id][chapter_id][section_id].append(video_info)
        except Exception as e:
            print(f"获取节视频信息失败: {e}")
            traceback.print_exc()

    def _extract_video_info(self, video: Dict) -> Optional[Dict]:
        """从API响应中提取视频信息"""
        # 检查是否有finished字段（讨论题等没有finished字段）
        if 'finished' not in video:
            print(f"⚠️ 跳过非视频内容: '{video.get('title', 'Unknown')}' "
                  f"(类型: {video.get('type', 'N/A')})")
            return None
        
        # 视频已完成，跳过
        if video['finished'] != 0:
            return None
        
        # 查找视频URL字段（兼容API的各种拼写错误）
        video_url_field = self._find_field(video, VIDEO_URL_FIELDS)
        if not video_url_field:
            print(f"⚠️ 视频 '{video.get('title', 'Unknown')}' "
                  f"(ID: {video.get('id', 'N/A')}) 缺少视频源，跳过")
            return None
        
        video_info = {
            'id': video['id'],
            'title': video['title'],
            'video_url': video[video_url_field],
            'pos': float(video.get('video_pos', 0))
        }
        
        # 尝试从API获取视频时长
        length_field = self._find_field(video, VIDEO_LENGTH_FIELDS)
        if length_field:
            try:
                video_info['length'] = float(video[length_field])
            except (ValueError, TypeError):
                pass
        
        return video_info

    @staticmethod
    def _find_field(data: Dict, field_names: List[str]) -> Optional[str]:
        """在字典中查找第一个存在且有值的字段"""
        for field_name in field_names:
            if field_name in data and data[field_name]:
                return field_name
        return None


class VideoPlayer(BaseAPI):
    """视频播放器类（通过监测finished字段完成观看）"""

    def __init__(self, cookie: str, catalog: Dict):
        super().__init__(cookie)
        self.catalog = catalog

    def play_all_videos(self):
        """播放（处理）所有视频"""
        for course_id in self.catalog:
            for chapter_id in sorted(self.catalog[course_id].keys()):
                for section_id in sorted(self.catalog[course_id][chapter_id].keys()):
                    content = self.catalog[course_id][chapter_id][section_id]
                    
                    if isinstance(content, dict):
                        # 有二级目录
                        for subsection_id in sorted(content.keys()):
                            for video in content[subsection_id]:
                                self._play_video(course_id, chapter_id, section_id, 
                                               video, subsection_id)
                    else:
                        # 无二级目录
                        for video in content:
                            self._play_video(course_id, chapter_id, section_id, video)

    def _play_video(self, course_id: int, chapter_id: int, section_id: int, 
                   video: Dict, subsection_id: Optional[int] = None):
        """
        播放单个视频（上传观看进度直到服务器返回finished=1）
        核心逻辑：只需要监测finished字段，无需ffmpeg等复杂逻辑
        """
        try:
            # 构建表单数据
            form_data = {
                'chapter_id': chapter_id,
                'cid': course_id,
                'hidemsg_': 'true',
                'network': DEFAULT_NETWORK,
                'resource_id': video['id'],
                'section_id': section_id,
                'source': DEFAULT_SOURCE
            }
            
            if subsection_id is not None:
                form_data['subsection_id'] = subsection_id
            
            # 获取视频源（仅用于显示）
            download_link = self._get_video_source(video)
            if not download_link:
                print("未找到有效的视频源，跳过该视频")
                return
            
            # 设置视频时长（动态策略）
            if 'length' in video and video['length']:
                form_data['video_length'] = float(video['length'])
                print(f'✅ 使用API提供的视频长度：{form_data["video_length"]} 秒')
            else:
                # 动态时长：初始设置一个合理值
                form_data['video_length'] = max(video['pos'] + PROGRESS_INCREMENT, DEFAULT_VIDEO_LENGTH)
                print(f'📺 使用动态时长模式：监测finished字段直到完成')
            
            # 开始上传观看进度
            self._upload_progress(video, form_data)
            
        except Exception as e:
            print(f"播放视频时发生错误: {e}")
            traceback.print_exc()
            print("跳过该视频，继续处理下一个")

    def _get_video_source(self, video: Dict) -> Optional[str]:
        """获取视频下载链接"""
        for index, source_key in enumerate(video['video_url']):
            source_info = video['video_url'][source_key]
            print(f"第 {index + 1} 个源：{source_info['source_name']} "
                  f"地址：{source_info['source']}")
            
            if index + 1 == DEFAULT_SOURCE:
                return source_info['source']
        
        return None

    def _upload_progress(self, video: Dict, form_data: Dict):
        """
        循环上传观看进度直到finished=1
        核心逻辑：只监测服务器返回的finished字段即可判断是否完成
        """
        form_data['video_pos'] = "%.2f" % video['pos']
        print(f"当前播放：{video['title']} 位置：{video['pos']}")
        
        res = self._send_post_request(API_URLS['mark_video'], form_data)
        print(f'返回json: {res}')
        
        retry_count = 0
        
        # 核心逻辑：只要finished=0就继续上传进度
        while res['data']['finished'] == 0 and retry_count < MAX_RETRIES:
            print(f'尚未观看完成，{PROGRESS_UPDATE_INTERVAL}秒后再次上传观看进度，请等待')
            self._show_progress_bar(PROGRESS_UPDATE_INTERVAL)
            
            # 更新播放位置
            video['pos'] += PROGRESS_INCREMENT
            form_data['video_pos'] = "%.2f" % video['pos']
            
            # 动态更新视频长度（如果没有API时长）
            if 'length' not in video or not video['length']:
                form_data['video_length'] = video['pos'] + PROGRESS_INCREMENT
            
            print(f'\n当前播放：{video["title"]} 位置：{video["pos"]:.0f}秒 '
                  f'({video["pos"]/60:.1f}分钟)')
            
            try:
                res = self._send_post_request(API_URLS['mark_video'], form_data)
                print(f'服务器响应: finished={res["data"]["finished"]}')
            except Exception as e:
                print(f"上传进度失败，3秒后重试: {e}")
                time.sleep(3)
                retry_count += 1
                continue
            
            retry_count += 1
        
        if res['data']['finished'] == 1:
            print(f"✅ {video['title']} 观看完成")
        else:
            print(f"⚠️ 视频 {video['title']} 达到最大重试次数，跳过")

    def _send_post_request(self, url: str, form_data: Dict) -> Dict:
        """发送POST请求"""
        print(form_data)
        res = requests.post(url, headers=self.headers, data=form_data)
        assert res.status_code == 200, f"网页返回状态码异常: {res.status_code}"
        return json.loads(res.text)

    @staticmethod
    def _show_progress_bar(seconds: int):
        """显示进度条"""
        for i in range(seconds):
            sys.stdout.write(f"\r[{'=' * i}{' ' * (seconds - i)}]")
            sys.stdout.flush()
            time.sleep(1)


class CookieManager:
    """Cookie管理类"""

    @staticmethod
    def read_cookie() -> str:
        """从cookies.txt文件读取Cookie"""
        if not os.path.exists(COOKIE_FILE):
            CookieManager._show_cookie_help()
            input("\n按回车键退出...")
            sys.exit(1)
        
        try:
            with open(COOKIE_FILE, 'r', encoding='utf-8') as f:
                cookie = f.read().strip()
            
            if not cookie:
                CookieManager._show_cookie_help()
                input("\n按回车键退出...")
                sys.exit(1)
            
            print("✅ 成功从 cookies.txt 读取 Cookie")
            return cookie
            
        except Exception as e:
            print(SEPARATOR_LINE)
            print(f"❌ 错误: 读取 cookies.txt 文件失败: {e}")
            print(SEPARATOR_LINE)
            traceback.print_exc()
            input("\n按回车键退出...")
            sys.exit(1)

    @staticmethod
    def _show_cookie_help():
        """显示如何获取Cookie的帮助信息"""
        print(SEPARATOR_LINE)
        print("❌ 错误: 未找到或无法读取 cookies.txt 文件！")
        print(SEPARATOR_LINE)
        print("\n📖 请按照以下步骤获取 Cookie：")
        print("\n1. 打开浏览器，访问 http://www.uooc.net.cn")
        print("2. 登录您的账号")
        print("3. 按 F12 打开开发者工具")
        print("4. 切换到 Network（网络）选项卡")
        print("5. 刷新页面（F5）")
        print("6. 在左侧请求列表中找到任意请求，点击它")
        print("7. 在右侧的 Headers（标头）中找到 Request Headers（请求标头）")
        print("8. 找到 Cookie 字段，复制整行 Cookie 的值（不包含 'Cookie:' 这几个字）")
        print("9. 在脚本所在目录创建 cookies.txt 文件")
        print("10. 将复制的 Cookie 值粘贴到 cookies.txt 文件中并保存")
        print("\n💡 注意: Cookie 值是一长串文本，类似：JSESSID=xxx; Hm_lvt_xxx=xxx; ...")
        print(SEPARATOR_LINE)


# ==================== 辅助函数 ====================

def has_videos_in_catalog(catalog: Dict) -> bool:
    """检查目录中是否有实际的视频"""
    for course_id, chapters in catalog.items():
        for chapter_id, sections in chapters.items():
            for section_id, content in sections.items():
                if isinstance(content, dict):
                    for subsection_id, videos in content.items():
                        if isinstance(videos, list) and len(videos) > 0:
                            return True
                elif isinstance(content, list) and len(content) > 0:
                    return True
    return False


def process_course(cookie: str, course_id: int, course_name: str) -> bool:
    """处理单个课程"""
    print("\n" + SEPARATOR_LINE)
    print(f"🎓 开始处理课程: {course_name} (ID: {course_id})")
    print(SEPARATOR_LINE)
    
    try:
        # 获取课程目录
        catalog_mgr = CatalogManager(cookie, course_id)
        catalog = catalog_mgr.get_available_catalog()
        
        if not catalog or not catalog.get(course_id):
            print(f"✅ 课程 {course_name} 暂无未完成的内容或全部已完成！")
            return True
        
        print(f"📚 课程目录结构: {catalog}")
        
        # 填充视频信息
        video_mgr = VideoManager(cookie, catalog)
        catalog = video_mgr.populate_video_info()
        
        # 检查是否有可处理的视频
        if not has_videos_in_catalog(catalog):
            print(f"⚠️ 课程 {course_name} 显示有未完成内容，但没有可处理的视频")
            print("   可能原因：")
            print("   1. 视频尚未开放")
            print("   2. 需要手动完成的内容（如测验、作业）")
            print("   3. 特殊格式的内容")
            return True
        
        # 播放视频
        print("🎬 开始处理视频...")
        player = VideoPlayer(cookie, catalog)
        player.play_all_videos()
        
        print(f"\n✅ 课程 {course_name} 本轮处理完成！")
        return True
        
    except Exception as e:
        print(f"\n❌ 处理课程 {course_name} 时发生错误: {e}")
        traceback.print_exc()
        return False


# ==================== 主程序 ====================

def main():
    """主函数"""
    print(SEPARATOR_LINE)
    print("🎓 UOOC 自动刷课脚本 - 优化版")
    print("💡 核心原理：通过监测finished字段判断视频是否完成")
    print(SEPARATOR_LINE)
    
    # 读取Cookie
    cookie = CookieManager.read_cookie()
    
    # 获取所有课程
    print("\n📖 正在获取课程列表...")
    course_mgr = CourseManager(cookie)
    courses = course_mgr.get_all_courses()
    
    if not courses:
        print("❌ 未找到任何课程，程序退出")
        input("\n按回车键退出...")
        return
    
    print(f"\n✅ 共找到 {len(courses)} 门课程")
    
    # 循环刷课
    round_num = 1
    course_stuck_count = {course['id']: 0 for course in courses}
    
    while True:
        print("\n" + SEPARATOR_LINE)
        print(f"🔄 第 {round_num} 轮刷课开始")
        print(SEPARATOR_LINE)
        
        has_unfinished = False
        
        # 处理每门课程
        for course in courses:
            # 跳过连续多次无法处理的课程
            if course_stuck_count[course['id']] >= MAX_STUCK_ROUNDS:
                print(f"\n⚠️ 课程 {course['name']} 连续 {MAX_STUCK_ROUNDS} "
                      f"轮无法处理，可能需要手动完成，已跳过")
                continue
            
            # 处理课程
            success = process_course(cookie, course['id'], course['name'])
            
            if success:
                # 检查是否还有未完成内容
                try:
                    catalog_mgr = CatalogManager(cookie, course['id'])
                    catalog = catalog_mgr.get_available_catalog()
                    
                    if catalog and catalog.get(course['id']):
                        video_mgr = VideoManager(cookie, catalog)
                        catalog = video_mgr.populate_video_info()
                        
                        if has_videos_in_catalog(catalog):
                            has_unfinished = True
                            course_stuck_count[course['id']] += 1
                            print(f"📝 课程 {course['name']} 仍有未完成内容 "
                                  f"(连续无进展次数: {course_stuck_count[course['id']]})")
                        else:
                            course_stuck_count[course['id']] = 0
                            print(f"✅ 课程 {course['name']} 无可处理视频，标记为完成！")
                    else:
                        course_stuck_count[course['id']] = 0
                        print(f"✅ 课程 {course['name']} 已全部完成！")
                        
                except Exception as e:
                    print(f"⚠️ 检查课程 {course['name']} 完成状态时出错: {e}")
                    course_stuck_count[course['id']] += 1
                    has_unfinished = True
        
        print("\n" + SEPARATOR_LINE)
        print(f"✅ 第 {round_num} 轮刷课完成")
        print(SEPARATOR_LINE)
        
        # 检查是否所有课程都完成或被跳过
        all_skipped = all(
            course_stuck_count[course['id']] >= MAX_STUCK_ROUNDS 
            for course in courses
        )
        
        if not has_unfinished:
            print("\n🎉 所有课程已全部完成！")
            break
        elif all_skipped:
            print("\n⚠️ 所有未完成的课程都无法自动处理")
            print("📝 可能原因：")
            print("  - 需要手动完成的内容（测验、作业、讨论等）")
            print("  - 视频尚未开放")
            print("  - 特殊格式的内容")
            print("\n💡 请手动登录网站检查课程状态")
            break
        
        # 等待下一轮
        print(f"\n⏳ 仍有课程未完成，等待 {ROUND_INTERVAL} 秒后开始第 {round_num + 1} 轮...")
        for i in range(ROUND_INTERVAL, 0, -1):
            sys.stdout.write(f"\r剩余 {i} 秒...")
            sys.stdout.flush()
            time.sleep(1)
        print("\n")
        
        round_num += 1
    
    print("\n🎉 所有任务已完成！")
    input("\n按回车键退出...")


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n⚠️ 用户中断程序")
        input("\n按回车键退出...")
    except Exception as e:
        print(f"\n❌ 程序发生未预期的错误: {e}")
        traceback.print_exc()
        input("\n按回车键退出...")
