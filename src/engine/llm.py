#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BubbleTrans - 大语言模型翻译引擎模块

本模块实现了与多模态LLM API的交互，直接识别图片中的文字并进行翻译。

主要功能：
1. 配置管理 - 从配置文件加载API密钥、模型、目标语言等设置
2. 图片翻译 - 直接将图片发送给多模态LLM，同时完成文字识别和翻译
3. 连接测试 - 测试API连接是否正常

支持的API：
- OpenRouter（推荐，支持多种模型）
- OpenAI官方API
- 兼容OpenAI API的其他服务

工作流程（v2.0）：
- 直接将图片发送给多模态LLM
- LLM同时完成文字识别和翻译
- 返回识别的原文和对应的译文

翻译规则：
1. 保持翻译简洁自然，适合漫画风格
2. 保留说话者的语气
3. 优先使用DC/Marvel的官方中文译名
4. 对于不确定的专有名词，保留原文或音译
5. 气泡内的拟声词（如"BAM""BOOM"）保留原样不翻译
"""

# ============================================================================
# 标准库导入
# ============================================================================
import os               # 操作系统功能（环境变量等）
import base64           # Base64编码解码（用于图片转码）
import difflib          # 原文片段对齐（防止模型把位置顺序写乱）
import re               # 正则表达式（用于解析LLM返回结果）
from typing import Optional  # 类型标注
from utils.cache import TranslationCache  # type: ignore[import-untyped]
from io import BytesIO  # 内存中的二进制流（用于图片缩放）

# ============================================================================
# 第三方库导入
# ============================================================================
# OpenAI Python客户端，支持与OpenAI兼容的API服务通信
from openai import OpenAI
# HTTP客户端，用于原生支持Anthropic Messages等非OpenAI协议
import httpx

# ============================================================================
# 项目内部模块导入
# ============================================================================
# 加载配置文件的工具函数
from utils.config import load_config


# ============================================================================
# TranslationError — 翻译异常（非崩溃性错误，用于 UI 弹窗提示）
# ============================================================================
class TranslationError(Exception):
    """翻译过程中发生的可恢复错误，如 API 限流、网络故障、密钥无效等"""
    pass


# ============================================================================
# 空页标记 — 模型显式声明"本页确实没有文字"时使用的占位符
# ============================================================================
# 历史上模型遇到无字页时会直接把标签内容留空，导致调用方无法区分
# "这页本来就没字" 和 "这次输出坏了"。现在要求模型显式写标记，
# 只有解析到这个标记才允许把空文本当作成功结果缓存。
EMPTY_PAGE_MARKERS = (
    "本页无文字",
    "[无文字]",
    "[本页无文字]",
    "（本页无文字）",
    "(本页无文字)",
    "[no text]",
)


def _is_empty_page_marker(text: str) -> bool:
    """判断解析出的段落文本是否为模型显式声明的"本页无文字"标记"""
    if not text:
        return False
    normalized = text.strip().lower()
    return any(marker.lower() in normalized for marker in EMPTY_PAGE_MARKERS)


# ============================================================================
# LLMEngine 类 - 大语言模型引擎
# ============================================================================
# 封装与LLM API的所有交互逻辑
#
# 使用方式：
# 1. 导入模块：from engine.llm import llm_engine
# 2. 配置API密钥：llm_engine.configure(api_key, base_url, model)
# 3. 设置目标语言：llm_engine.target_lang = "简体中文"
# 4. 调用翻译：origin_text, translated_text, summary_dict = llm_engine.translate_image(image_path)
#
# 设计模式：
# - 单例模式：全局只有一个llm_engine实例
# - 延迟初始化：直到需要时才创建OpenAI客户端
# ============================================================================
class LLMEngine:
    """
    大语言模型翻译引擎类
    
    负责与多模态LLM API通信，执行图片翻译任务。
    v2.0 将图片直接发送给多模态LLM，同时完成文字识别和翻译。
    
    属性：
        api_key: API密钥
        base_url: API服务器地址
        model: 使用的模型名称
        target_lang: 目标语言（如"简体中文"）
        use_vision: 是否启用Vision模式（始终为True）
        client: OpenAI客户端实例
    """
    
    # 语言标签映射：目标语言 -> XML 标签名
    LANG_TAG_MAP = {
        "简体中文": "中文",
        "繁體中文": "中文",
        "日本語": "日本語",
        "한국어": "한국어",
        "English": "English",
        "Français": "Français",
    }
    
    def __init__(self):
        """初始化LLM引擎，从配置文件加载设置"""
        # 默认配置
        self.api_key = ""                                       # API密钥
        self.base_url = "https://openrouter.ai/api/v1"          # 默认使用OpenRouter
        self.model = "google/gemini-2.0-flash-001"              # 默认模型
        self.target_lang = "简体中文"                            # 默认目标语言
        self.use_vision = True                                  # v2.0 始终使用Vision模式
        self.disable_thinking = True                            # 是否关闭深度思考/思维链
        self.protocol = "openai"                                # API协议: "openai" 或 "anthropic"
        self.client = None                                      # OpenAI客户端实例
        self.active_profile = "默认"                            # 当前激活的配置档案
        # 图上译文 / 长上下文设置（均由 config.json 控制）
        self.overlay_enabled = True
        self.overlay_font_px = 40
        self.overlay_font_reference_height = 3057
        self.overlay_min_font_px = 10
        self.overlay_card_size = "text"
        self.overlay_font_reference = "height"
        self.supports_long_context = False
        self.vision_max_side = 2400
        
        # 翻译缓存（由 MainWindow 注入）
        self.cache: Optional[TranslationCache] = None
        self.last_from_cache = False

        # 从配置文件加载设置
        self._load_from_config()
    
    def _load_from_config(self):
        """
        从配置文件加载设置（支持配置档案 + 旧格式自动迁移）
        
        读取config.json中的API配置
        """
        config = load_config()
        
        # 通用设置
        self.target_lang = config.get("target_lang", "简体中文")
        self.use_vision = config.get("use_vision", True)
        self.overlay_enabled = bool(config.get("overlay_enabled", True))
        self.overlay_font_px = int(config.get("overlay_font_px", 40) or 40)
        self.overlay_font_reference_height = int(config.get("overlay_font_reference_height", 3057) or 3057)
        self.overlay_min_font_px = int(config.get("overlay_min_font_px", 10) or 10)
        self.overlay_card_size = str(config.get("overlay_card_size", "text") or "text")
        self.overlay_font_reference = str(config.get("overlay_font_reference", "height") or "height")
        self.supports_long_context = bool(config.get("supports_long_context", False))
        self.vision_max_side = int(config.get("vision_max_side", 2400) or 2400)
        
        # ===== 自动迁移旧格式 =====
        if "profiles" not in config:
            # 旧格式：单套配置 → 迁移为配置档案
            from utils.config import save_config
            old_api_key = config.get("api_key", "")
            old_base_url = config.get("base_url", "https://openrouter.ai/api/v1")
            old_model = config.get("model", "google/gemini-2.0-flash-001")
            config["profiles"] = {
                "默认": {
                    "api_key": old_api_key,
                    "base_url": old_base_url,
                    "model": old_model,
                    "disable_thinking": True,
                    "protocol": "openai",
                }
            }
            config["active_profile"] = "默认"
            # 清理旧字段
            for key in ("api_key", "base_url", "model"):
                config.pop(key, None)
            save_config(config)
        
        # ===== 加载当前档案 =====
        self.active_profile = config.get("active_profile", "默认")
        profiles = config.get("profiles", {})
        profile = profiles.get(self.active_profile, {})
        self.api_key = profile.get("api_key", "")
        self.base_url = profile.get("base_url", "https://openrouter.ai/api/v1")
        self.model = profile.get("model", "google/gemini-2.0-flash-001")
        self.protocol = profile.get("protocol", "openai")
        self.disable_thinking = profile.get("disable_thinking", config.get("disable_thinking", True))
        
        # 如果有API密钥，配置客户端
        if self.api_key:
            self.configure(
                self.api_key,
                self.base_url,
                self.model,
                disable_thinking=self.disable_thinking,
                protocol=self.protocol
            )
    
    def get_profiles(self):
        """获取所有配置档案"""
        config = load_config()
        return config.get("profiles", {})
    
    def switch_profile(self, name):
        """切换到指定配置档案"""
        config = load_config()
        profiles = config.get("profiles", {})
        if name in profiles:
            config["active_profile"] = name
            from utils.config import save_config
            save_config(config)
            # 重新加载
            self._load_from_config()
    
    def save_profile(self, name, api_key, base_url, model, disable_thinking=True, protocol="openai"):
        """保存/更新一个配置档案"""
        config = load_config()
        if "profiles" not in config:
            config["profiles"] = {}
        config["profiles"][name] = {
            "api_key": api_key,
            "base_url": base_url,
            "model": model,
            "disable_thinking": disable_thinking,
            "protocol": (protocol or "openai").lower(),
        }
        if name == self.active_profile:
            config["active_profile"] = name
        from utils.config import save_config
        save_config(config)
    
    def delete_profile(self, name):
        """删除配置档案"""
        config = load_config()
        profiles = config.get("profiles", {})
        if name in profiles and len(profiles) > 1:
            del profiles[name]
            if config.get("active_profile") == name:
                # 切换到第一个剩余档案
                config["active_profile"] = next(iter(profiles.keys()))
            from utils.config import save_config
            save_config(config)
            # 重新加载
            self._load_from_config()
    
    @staticmethod
    def _get_anthropic_endpoint(base_url: str) -> str:
        """根据 Base URL 自动生成 Anthropic Messages 接口地址"""
        url = (base_url or "").rstrip('/')
        if url.endswith('/messages'):
            return url
        if url.endswith('/v1'):
            return f"{url}/messages"
        return f"{url}/v1/messages"

    @staticmethod
    def _get_anthropic_headers(api_key: str) -> dict:
        """生成符合 Anthropic 规范与中转代理兼容的请求头"""
        return {
            "x-api-key": api_key,
            "Authorization": f"Bearer {api_key}",
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

    def configure(self, api_key, base_url=None, model=None, disable_thinking=True, protocol="openai"):
        """
        配置LLM引擎
        
        设置API密钥、服务器地址、模型以及深度思考选项和协议
        
        参数:
            api_key: API密钥（必需）
            base_url: API服务器地址（可选）
            model: 模型名称（可选）
            disable_thinking: 是否关闭深度思考（默认True）
            protocol: 协议类型（"openai" 或 "anthropic"，默认"openai"）
        """
        self.api_key = api_key
        self.disable_thinking = disable_thinking
        self.protocol = (protocol or "openai").lower()
        
        # 更新服务器地址，去除末尾的斜杠
        if base_url:
            self.base_url = base_url.rstrip('/')
            # OpenAI 兼容协议下自动补 /v1（仅当只有域名时）
            if self.protocol == "openai":
                from urllib.parse import urlparse
                parsed = urlparse(self.base_url)
                if (not parsed.path or parsed.path == '/') and '/v1' not in self.base_url:
                    self.base_url += '/v1'
        
        # 更新模型名称
        if model:
            self.model = model
        
        # 初始化客户端
        if self.api_key and self.protocol == "openai":
            # 为OpenRouter设置特殊的HTTP头
            default_headers = None
            if "openrouter.ai" in self.base_url:
                default_headers = {
                    "HTTP-Referer": "https://github.com",
                    "X-Title": "BubbleTrans",
                }
            
            # 创建OpenAI客户端
            self.client = OpenAI(
                base_url=self.base_url,
                api_key=self.api_key,
                default_headers=default_headers
            )
        else:
            # Anthropic 协议直接通过 httpx 进行 HTTP 调用，不需要 OpenAI 实例
            self.client = None
    
    @staticmethod
    def _add_grid(img):
        """给发送给模型的副本画浅色 10x10 坐标网格（显示图不受影响）。"""
        from PIL import Image, ImageDraw, ImageFont

        base = img.convert("RGBA")
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        w, h = base.size
        line_color = (255, 255, 255, 115)
        edge_color = (255, 255, 0, 220)
        for i in range(1, 10):
            x = round(w * i / 10)
            y = round(h * i / 10)
            draw.line([(x, 0), (x, h)], fill=line_color, width=max(1, w // 1000))
            draw.line([(0, y), (w, y)], fill=line_color, width=max(1, h // 1000))
        font_size = max(12, min(w, h) // 55)
        font_root = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or ""
        font_path = os.path.join(font_root, "Fonts", "arial.ttf")
        try:
            font = ImageFont.truetype(font_path, font_size)
        except OSError:
            font = ImageFont.load_default()
        for i in range(0, 11):
            x = round(w * i / 10)
            y = round(h * i / 10)
            label = str(i * 100)
            if i < 10:
                draw.text((min(x + 3, w - 40), 2), label, fill=edge_color, font=font)
                draw.text((2, min(y + 3, h - font_size - 2)), label, fill=edge_color, font=font)
        return Image.alpha_composite(base, overlay).convert("RGB")

    def encode_image(self, image_path, max_size=2400, with_grid=False):
        """
        将图片编码为Base64格式，自动缩放大图以加速传输
        
        用于将图片数据发送给多模态LLM API
        
        参数:
            image_path: 图片文件路径
            max_size: 图片最长边的最大像素数（默认2400，设0则不缩放）
            with_grid: 是否给发送副本叠加浅色坐标网格
            
        返回:
            Base64编码的字符串，失败返回None
        """
        if not os.path.exists(image_path):
            return None
        
        try:
            from PIL import Image
            img = Image.open(image_path)
            # 自动缩放：如果最长边超过 max_size，等比缩小
            if max_size > 0:
                w, h = img.size
                longest = max(w, h)
                if longest > max_size:
                    ratio = max_size / longest
                    new_size = (int(w * ratio), int(h * ratio))
                    img = img.resize(new_size, Image.Resampling.LANCZOS)
            if with_grid:
                img = self._add_grid(img)
            # 转为 JPEG 字节流（压缩率 85，兼顾质量与体积）
            buffer = BytesIO()
            img.save(buffer, format='JPEG', quality=85)
            return base64.b64encode(buffer.getvalue()).decode('utf-8')
        except Exception:
            # 降级：Pillow 处理失败时，回退到原始文件读取
            with open(image_path, "rb") as image_file:
                return base64.b64encode(image_file.read()).decode('utf-8')
    
    def _get_language_tag(self, target_lang):
        """
        获取目标语言对应的XML标签名
        
        参数:
            target_lang: 目标语言名称
            
        返回:
            XML标签名字符串
        """
        return self.LANG_TAG_MAP.get(target_lang, target_lang)
    
    def _build_system_prompt(self, target_lang, with_blocks=False):
        """
        构建系统提示词
        
        生成用于指导多模态LLM同时进行文字识别和翻译的系统提示词
        
        参数:
            target_lang: 目标语言（如"简体中文"）
            with_blocks: 是否同时要求返回图上译文的归一化坐标
            
        返回:
            系统提示词字符串
        """
        lang_tag = self._get_language_tag(target_lang)
        if with_blocks:
            position_block = """
<位置>
1|dialogue|120,300,360,480|原文开头片段
2|narration|500,100,800,220|原文开头片段
</位置>
"""
            position_rules = """
位置块要求：
- 每行格式：序号|类型|x1,y1,x2,y2|原文开头片段
- 原文片段：复制该段原文的前 6-12 个词（或前 20-40 个字符），用 | 分隔；片段中不要包含 | 或换行
- 必须按 <原文> 段落顺序输出；不要按页面空间顺序重新排序
- 序号必须与 <原文> 段落序号一致
- 类型定义：dialogue=角色对话；narration=旁白/叙述框；sfx=短拟声词（BAM、WHOOSH、SSSS 等）；other=标题、招牌、其他
- 长段旁白/叙述框必须标 narration，不能标成 sfx
- 坐标是相对整张图的 0-1000 归一化坐标，左上角为 (0,0)，右下角为 (1000,1000)
- 图中叠加了浅色 10x10 网格，边缘标有 0-1000；请用它校准坐标
- 整张图只有一个坐标系，不要按分镜、左右页或裁剪区域重置坐标
- 每段一行，行数和顺序必须与原文/译文段落一一对应
- 不要合并不同气泡；文字竖排或倾斜时给轴对齐外接框
- 确实无法定位时写 0,0,0,0
"""
            order_note = f"无论本页文字多少，<原文>、<{lang_tag}>、<位置>、<总结> 四个标签块必须全部输出，顺序不变。禁止只输出总结而省略原文和译文"
        else:
            position_block = ""
            position_rules = ""
            order_note = f"无论本页文字多少，<原文>、<{lang_tag}>、<总结> 三个标签块必须全部输出，顺序不变。禁止只输出总结而省略原文和译文"
        if with_blocks:
            noun_rule = "- 专有名词（人名、地名、组织等）：直接译成中文，不要在译文中用括号标注原文；原文已在<原文>中保留。不确定译名时保留原文"
        else:
            noun_rule = "- 专有名词（人名、地名、组织等）：翻译为中文，并在其后用括号标注原文。不确定译名时保留原文"
        return f"""你是一个专业的漫画翻译与本地化专家。你的任务是：
1. 识别图片中所有文字，按阅读顺序整理成段落
2. 将原文翻译成{target_lang}

核心原则：译文读起来必须像中文漫画的台词，不能像翻译出来的文字。

翻译风格要求：
- 口语化：用角色会说的话，不是书面语。大声读出来如果不自然就重写
- 角色入戏：根据上下文判断角色的性格和情绪（傲慢、愤怒、讽刺、冷漠、恐惧等），让译文字字符合人设
- 拒绝翻译腔：不要照搬英文句式。英文的被动语态、长从句在中文里要拆开、改顺、说人话
- 简洁有力：漫画气泡空间有限，一个气泡就是一句话，别堆修饰词
- 善用语气词：适当使用吧、啊、呢、嘛、哦、嗯等，但不要滥用卖萌
- 节奏感：战斗/争吵用短句快节奏，叙述/独白可稍长但不啰嗦
- 专名一致：同一角色名、地名、组织名的译法全文统一
- 剧情总结要求：2-4句话概括本页关键事件，提到角色、场景、推进点，纯叙述不评价
- 翻译备注要求：列出专名译法、双关语、文化梗等特殊处理，无则写"本页无特殊翻译处理"

输出格式严格要求如下（不要添加任何额外说明）：

<原文>
段落一的内容…

段落二的内容…
</原文>

<{lang_tag}>
段落一的翻译…

段落二的翻译…
</{lang_tag}>
{position_block}
{position_rules}
注意：
- 严格使用空行分隔段落：每个段落之后必须跟一个空行再写下一个段落（即用两个换行符 \\n\\n，不是单个换行）
- 原文和译文段落数量必须一一对应
- 原文中的英文如全是大写（美漫常见格式），请在<原文>中转为正常大小写格式以便中文读者阅读（如"I'M GOING"→"I'm going"）。拟声词保留原样
- {noun_rule}
- 不确定的内容保留原文并标注[?]
- {order_note}
- 如果本页确实没有任何文字（纯画面页），请在 <原文> 和 <{lang_tag}> 里都写"本页无文字"，不要留空

<总结>
<剧情>
2-4句话概括本页发生的关键事件。提到出场角色、场景变化、剧情推进点。纯叙述，不评价。
</剧情>
<备注>
列出本页翻译中的特殊处理（专名译法、双关语、文化梗解释）。没有特殊情况时写"本页无特殊翻译处理"。每条一行，简洁。
</备注>
</总结>"""
    
    def _parse_response(self, response_text, target_lang):
        """
        解析LLM返回的结果

        从带XML标签的响应中提取原文、译文和总结

        参数:
            response_text: LLM返回的原始文本
            target_lang: 目标语言

        返回:
            (origin_text, translated_text, summary_dict) 三元组
            - origin_text: 识别到的原文文本（段落间 \n\n 分隔）
            - translated_text: 翻译后的译文文本（段落间 \n\n 分隔）
            - summary_dict: 包含"plot"（剧情总结）、"notes"（翻译备注）和"blocks"（图上译文位置）的字典

        异常:
            TranslationError: 响应缺少 <原文> / <目标语言> 标签，或解析结果为空。
                这类响应属于「模型输出坏了」（被 max_tokens 截断、只回了总结、
                或者干脆只回了一句话），必须报错而不是静默返回空字符串 ——
                否则空结果会被当成翻译成功写进缓存，该页将永久显示空白。
        """
        lang_tag = self._get_language_tag(target_lang)

        # 提取原文（标签后可能有或没有换行）
        origin_match = re.search(r'<原文>\s*(.*?)</原文>', response_text, re.DOTALL)
        origin_text = origin_match.group(1).strip() if origin_match else ""

        # 提取译文（标签后可能有或没有换行）
        trans_pattern = rf'<{re.escape(lang_tag)}>\s*(.*?)</{re.escape(lang_tag)}>'
        trans_match = re.search(trans_pattern, response_text, re.DOTALL)
        translated_text = trans_match.group(1).strip() if trans_match else ""

        # ===== 严格校验：缺标签或内容为空 → 判定为失败输出 =====
        # 例外：模型在两边都显式声明"本页无文字"时，说明这是真的无字页，允许空文本
        empty_page = (
            origin_match is not None
            and trans_match is not None
            and _is_empty_page_marker(origin_text)
            and _is_empty_page_marker(translated_text)
        )
        if not empty_page:
            if not origin_match:
                raise TranslationError(
                    "模型输出缺少 <原文> 段落（可能被截断或未按格式输出），已放弃本次结果，请重试"
                )
            if not trans_match:
                raise TranslationError(
                    f"模型输出缺少 <{lang_tag}> 段落（可能被截断或未按格式输出），已放弃本次结果，请重试"
                )
            if not origin_text:
                raise TranslationError("模型返回的 <原文> 为空，已放弃本次结果，请重试")
            if not translated_text:
                raise TranslationError(f"模型返回的 <{lang_tag}> 译文为空，已放弃本次结果，请重试")

        # 后处理：强制段落分隔 + 大小写归一化
        if empty_page:
            origin_text = ""
            translated_text = ""
        origin_text = self._normalize_paragraphs(origin_text)
        translated_text = self._normalize_paragraphs(translated_text)
        origin_text = self._normalize_case(origin_text)

        # 提取总结
        plot_text = ""
        notes_text = ""
        summary_match = re.search(r'<总结>\s*(.*?)</总结>', response_text, re.DOTALL)
        if summary_match:
            summary_content = summary_match.group(1)
            plot_match = re.search(r'<剧情>\s*(.*?)</剧情>', summary_content, re.DOTALL)
            if plot_match:
                plot_text = plot_match.group(1).strip()
            notes_match = re.search(r'<备注>\s*(.*?)</备注>', summary_content, re.DOTALL)
            if notes_match:
                notes_text = notes_match.group(1).strip()

        blocks = self._parse_position_blocks(response_text, origin_text, translated_text)
        summary_dict = {"plot": plot_text, "notes": notes_text, "blocks": blocks}

        return origin_text, translated_text, summary_dict
    
    def _normalize_paragraphs(self, text):
        """确保段落间用空行分隔（兼容模型不遵循指令的情况）"""
        if not text:
            return text
        # 按连续换行符拆分为段落，再用双换行重新拼接
        paragraphs = re.split(r'\n+', text.strip())
        paragraphs = [p.strip() for p in paragraphs if p.strip()]
        return '\n\n'.join(paragraphs)
    
    def _normalize_case(self, text):
        """将全大写的英文原文转为正常大小写以提升可读性"""
        if not text:
            return text
        lines = text.split('\n')
        result = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                result.append('')
                continue
            # 如果该行英文占比 > 60% 且大写字母占比 > 70%，则转换
            alpha_chars = [c for c in stripped if c.isalpha()]
            if alpha_chars:
                upper_ratio = sum(1 for c in alpha_chars if c.isupper()) / len(alpha_chars)
                if upper_ratio > 0.7:
                    # 保留全部大写的短词（如拟声词）：长度 ≤ 5 且全大写则保留
                    words = stripped.split()
                    normalized_words = []
                    for w in words:
                        clean = w.strip(".,!?;:'\"")
                        if len(clean) <= 5 and clean.isupper() and clean.isalpha():
                            normalized_words.append(clean)  # 保留短大写词
                        else:
                            normalized_words.append(w.capitalize())
                    line = ' '.join(normalized_words)
            result.append(line)
        return '\n'.join(result)

    @staticmethod
    def _match_position_snippet(snippet, origin_paras, used_indices):
        """用原文片段找对应段落；返回段落下标或 None。"""
        if not snippet:
            return None
        needle = snippet.lower().strip()
        if not needle:
            return None
        best_idx = None
        best_score = 0.0
        for i, para in enumerate(origin_paras):
            if i in used_indices:
                continue
            hay = para.lower().strip()
            if hay.startswith(needle):
                score = 1.0
            elif needle in hay:
                score = 0.95
            else:
                window = hay[:max(len(needle) + 20, 40)]
                score = difflib.SequenceMatcher(None, needle, window).ratio()
            if score > best_score:
                best_score = score
                best_idx = i
        if best_idx is not None and best_score >= 0.55:
            return best_idx
        return None

    def _parse_position_blocks(self, response_text, origin_text, translated_text):
        """解析 <位置> 块，把段落译文和 0..1000 bbox 合成 blocks 列表。

        优先用每行末尾的原文片段对齐段落；只有模型没给片段时才退回按序号对齐。
        这样即使模型把 <位置> 按页面空间顺序重排，也不会让后续框整体错位。
        """
        match = re.search(r'<位置>\s*(.*?)</位置>', response_text, re.DOTALL)
        if not match:
            return []

        origin_paras = [p.strip() for p in re.split(r'\n\s*\n', (origin_text or '').strip()) if p.strip()]
        trans_paras = [p.strip() for p in re.split(r'\n\s*\n', (translated_text or '').strip()) if p.strip()]
        if not origin_paras or not trans_paras:
            return []

        blocks = []
        used = set()
        for raw_line in match.group(1).splitlines():
            line = raw_line.strip().strip('|').strip()
            if not line:
                continue
            line = line.replace('[', '').replace(']', '').replace('(', '').replace(')', '').replace('，', ',')
            m = re.match(
                r'^(\d+)\s*\|\s*([A-Za-z]+)?\s*\|?\s*'
                r'(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*'
                r'(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)'
                r'(?:\s*\|\s*(.*))?$',
                line,
            )
            if not m:
                continue
            line_id = int(m.group(1))
            snippet = (m.group(7) or '').strip()
            idx = self._match_position_snippet(snippet, origin_paras, used)
            if idx is None and not snippet:
                idx = line_id - 1
            if idx is None or idx < 0 or idx >= len(origin_paras) or idx >= len(trans_paras):
                continue
            if idx in used:
                continue
            used.add(idx)
            block_type = (m.group(2) or 'dialogue').strip().lower()
            if block_type not in ('dialogue', 'narration', 'sfx', 'other'):
                block_type = 'other'
            coords = [float(m.group(i)) for i in range(3, 7)]
            if max(abs(v) for v in coords) <= 1.5:
                coords = [v * 1000 for v in coords]
            x1, y1, x2, y2 = [max(0, min(1000, round(v))) for v in coords]
            if x2 < x1:
                x1, x2 = x2, x1
            if y2 < y1:
                y1, y2 = y2, y1
            if x1 == 0 and y1 == 0 and x2 == 0 and y2 == 0:
                continue
            blocks.append({
                'id': idx + 1,
                'type': block_type,
                'original': origin_paras[idx],
                'translation': trans_paras[idx],
                'bbox': [x1, y1, x2, y2],
                'reading_order': idx + 1,
                'snippet': snippet,
            })
        blocks.sort(key=lambda b: b['reading_order'])
        return blocks

    def translate_image(self, image_path, context: str | None = None):
        """
        翻译图片中的文字

        直接将图片发送给多模态LLM，同时完成文字识别和翻译。
        这是v2.0的核心翻译方法，替代了旧的translate方法。

        参数:
            image_path: 图片文件路径
            context: 可选的前情提要上下文文本（如"【前情提要】\n第5页：…"），
                     作为额外的系统提示注入，帮助 LLM 保持跨页剧情连贯。
                     为 None 或空字符串时行为与之前一致。

        返回:
            (origin_text, translated_text, summary_dict) 三元组
            - origin_text: 识别的原文文本（段落间 \n\n 分隔）
            - translated_text: 译文文本（段落间 \n\n 分隔）
            - summary_dict: 包含"plot"（剧情总结）、"notes"（翻译备注）和"blocks"（图上译文位置）的字典

        异常:
            TranslationError: API 未配置、文件不存在、编码失败、API 调用失败等
                              调用后可通过 self.last_from_cache 判断结果是否来自缓存。
        """
        self.last_from_cache = False

        # 检查凭据配置
        if not self.api_key:
            raise TranslationError("API 未配置，请前往设置页面配置 API 密钥")
        if self.protocol == "openai" and not self.client:
            raise TranslationError("OpenAI 客户端未初始化，请前往设置页面配置 API 密钥")

        # 检查图片文件是否存在
        if not os.path.exists(image_path):
            raise TranslationError(f"图片文件不存在: {image_path}")

        # ===== 查询翻译缓存 =====
        if self.cache:
            mtime = os.path.getmtime(image_path)
            cached = self.cache.get(image_path, mtime)
            if cached:
                cached_summary = cached.get("summary") or {}
                cached_blocks = cached_summary.get("blocks") or []
                has_text = bool((cached.get("original") or "").strip() or (cached.get("translated") or "").strip())
                # 旧缓存只有译文、没有图上位置，或者 blocks 没有原文片段（旧版对齐方式）。
                # 开启 overlay 时重新请求一次，成功后写回带 snippet 的新缓存。
                needs_positions = not cached_blocks or all(not b.get("snippet") for b in cached_blocks)
                if not (self.overlay_enabled and has_text and needs_positions):
                    self.last_from_cache = True
                    return cached["original"], cached["translated"], cached_summary

        # ===== 构建系统提示词 =====
        system_prompt = self._build_system_prompt(self.target_lang, with_blocks=self.overlay_enabled)
        if context:
            system_prompt = system_prompt + "\n\n" + context

        # ===== 编码图片 =====
        base64_image = self.encode_image(
            image_path,
            max_size=self.vision_max_side,
            with_grid=self.overlay_enabled,
        )
        if not base64_image:
            raise TranslationError(f"图片编码失败: {image_path}")
        
        # ===== 根据协议分发调用 =====
        if self.protocol == "anthropic":
            return self._translate_image_anthropic(image_path, base64_image, system_prompt)
        else:
            return self._translate_image_openai(image_path, base64_image, system_prompt)

    def _translate_image_openai(self, image_path, base64_image, system_prompt):
        """通过 OpenAI 兼容协议 (Chat Completions) 执行翻译"""
        messages = [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{base64_image}"
                        }
                    }
                ]
            }
        ]
        
        try:
            req_params = {
                "model": self.model,
                "messages": messages,
                "max_tokens": 3072,
            }
            if self.disable_thinking:
                req_params["extra_body"] = {"thinking": {"type": "disabled"}}
                req_params["temperature"] = 0.3

            response = self.client.chat.completions.create(**req_params)
            
            response_text = response.choices[0].message.content
            if not response_text:
                fallback = self._try_cache_fallback(image_path)
                if fallback:
                    return fallback
                raise TranslationError("模型返回了空内容，请重试或切换模型")

            return self._parse_response(response_text, self.target_lang)
            
        except TranslationError:
            raise
        except Exception as e:
            fallback = self._try_cache_fallback(image_path)
            if fallback:
                return fallback
            raise TranslationError(f"API 调用失败: {e}")

    def _translate_image_anthropic(self, image_path, base64_image, system_prompt):
        """通过 Anthropic 兼容协议 (Messages) 执行翻译"""
        endpoint = self._get_anthropic_endpoint(self.base_url)
        headers = self._get_anthropic_headers(self.api_key)
        
        user_content = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": base64_image,
                }
            },
            {
                "type": "text",
                "text": "请识别画面中的所有文字，并按系统提示要求输出原文、译文及本页总结。"
            }
        ]
        
        payload = {
            "model": self.model,
            "max_tokens": 3072,
            "system": system_prompt,
            "messages": [
                {
                    "role": "user",
                    "content": user_content,
                }
            ],
        }
        
        if self.disable_thinking:
            payload["thinking"] = {"type": "disabled"}
            payload["temperature"] = 0.3

        try:
            with httpx.Client(timeout=60.0) as http_client:
                resp = http_client.post(endpoint, headers=headers, json=payload)
                if resp.status_code != 200:
                    raise TranslationError(f"Anthropic API 请求错误 ({resp.status_code}): {resp.text}")
                data = resp.json()
                text_blocks = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
                response_text = "".join(text_blocks).strip()
                
            if not response_text:
                fallback = self._try_cache_fallback(image_path)
                if fallback:
                    return fallback
                raise TranslationError("模型返回了空内容，请重试或切换模型")

            return self._parse_response(response_text, self.target_lang)
            
        except TranslationError:
            raise
        except Exception as e:
            fallback = self._try_cache_fallback(image_path)
            if fallback:
                return fallback
            raise TranslationError(f"Anthropic 调用失败: {e}")
    
    def _try_cache_fallback(self, image_path):
        """
        尝试从缓存中降级获取同一图片的历史翻译（忽略 mtime）

        返回:
            命中时返回 (origin, translated, summary) 三元组
            未命中返回 None
        """
        if not self.cache:
            return None
        cached = self.cache.get_fallback(image_path)
        if cached:
            self.last_from_cache = True
            return cached["original"], cached["translated"], cached["summary"]
        return None
    
    def test_connection(self, api_key, base_url, model, disable_thinking=True, protocol="openai"):
        """
        测试API连接
        
        用于设置对话框中测试API配置是否正确
        
        参数:
            api_key: API密钥
            base_url: API服务器地址
            model: 模型名称
            disable_thinking: 是否关闭思考（默认True）
            protocol: 协议类型（"openai" 或 "anthropic"）
            
        返回:
            (成功与否, 详细信息)
        """
        import traceback
        import json
        
        debug_info = []
        protocol = (protocol or "openai").lower()
        
        try:
            clean_base_url = (base_url or "").rstrip('/')
            
            debug_info.append("=== Debug Information ===")
            debug_info.append(f"Protocol: {protocol}")
            debug_info.append(f"Target URL: {clean_base_url}")
            debug_info.append(f"Model: {model}")
            debug_info.append(f"Disable Thinking: {disable_thinking}")
            debug_info.append(f"API Key: {api_key[:4]}...{api_key[-4:] if len(api_key) > 8 else '****'}")
            
            http_proxy = os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
            https_proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
            debug_info.append(f"HTTP_PROXY: {http_proxy}")
            debug_info.append(f"HTTPS_PROXY: {https_proxy}")
            
            if protocol == "anthropic":
                endpoint = self._get_anthropic_endpoint(clean_base_url)
                headers = self._get_anthropic_headers(api_key)
                debug_info.append(f"Anthropic Endpoint: {endpoint}")
                debug_info.append("Attempting Anthropic messages test...")
                
                payload = {
                    "model": model,
                    "messages": [{"role": "user", "content": "Hi"}],
                    "max_tokens": 10,
                }
                if disable_thinking:
                    payload["thinking"] = {"type": "disabled"}
                
                with httpx.Client(timeout=10.0) as http_client:
                    resp = http_client.post(endpoint, headers=headers, json=payload)
                    debug_info.append(f"HTTP Status: {resp.status_code}")
                    if resp.status_code == 200:
                        data = resp.json()
                        text_blocks = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
                        debug_info.append(f"Content: {''.join(text_blocks)}")
                        return True, "Anthropic 协议连接成功！\n\n" + "\n".join(debug_info)
                    else:
                        debug_info.append(f"Response Error: {resp.text}")
                        curl_cmd = f'curl.exe -v "{endpoint}" -H "x-api-key: {api_key}" -H "anthropic-version: 2023-06-01" -H "content-type: application/json" -d "{{\\"model\\": \\"{model}\\", \\"messages\\": [{{\\"role\\": \\"user\\", \\"content\\": \\"Hi\\"}}]}}"'
                        debug_info.append("\n=== Manual Test Command ===")
                        debug_info.append(curl_cmd)
                        return False, "\n".join(debug_info)

            else:
                # OpenAI 兼容协议
                default_headers = None
                if "openrouter.ai" in clean_base_url:
                    default_headers = {
                        "HTTP-Referer": "https://github.com",
                        "X-Title": "BubbleTrans",
                    }
                    debug_info.append(f"Headers: {json.dumps(default_headers)}")
                
                test_client = OpenAI(
                    base_url=clean_base_url,
                    api_key=api_key,
                    default_headers=default_headers,
                    timeout=10.0
                )
                
                debug_info.append("Attempting OpenAI chat completion...")
                test_req = {
                    "model": model,
                    "messages": [{"role": "user", "content": "Hi"}],
                    "max_tokens": 10,
                }
                if disable_thinking:
                    test_req["extra_body"] = {"thinking": {"type": "disabled"}}

                response = test_client.chat.completions.create(**test_req)
                
                debug_info.append("Response received.")
                content = getattr(response, 'choices', None)
                if content is not None:
                    debug_info.append(f"Content: {response.choices[0].message.content}")
                else:
                    debug_info.append(f"Raw response: {str(response)[:200]}")
                
                return True, "OpenAI 兼容协议连接成功！\n\n" + "\n".join(debug_info)
            
        except Exception as e:
            debug_info.append(f"ERROR: {str(e)}")
            debug_info.append("=== Traceback ===")
            debug_info.append(traceback.format_exc())
            return False, "\n".join(debug_info)


# ============================================================================
# 全局单例实例
# ============================================================================
# 创建全局唯一的LLM引擎实例
# 这样整个应用只需要一个客户端连接
llm_engine = LLMEngine()
