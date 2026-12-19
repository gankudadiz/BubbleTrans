#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BubbleTrans - 压缩包工具模块

本模块提供漫画压缩包（.cbz / .zip / .cbr）的检测与解压功能。

功能说明：
1. is_archive - 判断路径是否为支持的压缩包文件
2. extract_to_temp - 将压缩包解压到项目本地缓存目录，返回目录和图片列表

注意事项：
- .cbz / .zip 使用标准库 zipfile，零额外依赖
- .cbr 使用项目内嵌的 7z.exe（bin/ 目录），通过 subprocess 调用
- 解压目录根据压缩包路径 MD5 生成固定目录（确保跨会话缓存命中），保留在项目 cache/ 下
- 二次打开同一压缩包时复用已有缓存目录，跳过解压
- 过滤 __MACOSX/ 资源叉和 .DS_Store 垃圾文件
"""

# ============================================================================
# 标准库导入
# ============================================================================
import os             # 文件路径操作
import shutil          # 目录清理（RAR 解压失败时的资源回收）
import subprocess     # 调用外部 7z.exe（RAR/CBR 解压）
import sys            # 平台判断（CREATE_NO_WINDOW）
import time           # 恢复 ZIP 内部时间戳
import zipfile        # ZIP 压缩包读写（标准库）

import logging        # 日志
from utils.paths import get_app_root, get_project_cache_dir  # 项目根与缓存目录

_logger = logging.getLogger("BubbleTrans")

# ============================================================================
# 常量定义
# ============================================================================

# 支持的压缩包后缀（小写）
ARCHIVE_EXTS = ('.cbz', '.zip', '.cbr')

# 面向用户的格式说明
SUPPORTED_ARCHIVE_LABEL = ".cbz / .zip / .cbr"

# 图片文件后缀（小写）
IMAGE_EXTS = ('.jpg', '.jpeg', '.png', '.webp', '.bmp')

# 压缩包缓存目录前缀
ARC_CACHE_PREFIX = "arc_"


def get_archive_cache_dir(archive_path: str) -> str:
    """根据压缩包路径生成确定性的缓存目录路径（不创建目录，仅返回路径）"""
    import hashlib
    archive_hash = hashlib.md5(archive_path.encode('utf-8')).hexdigest()[:12]
    return os.path.join(get_project_cache_dir(), f"{ARC_CACHE_PREFIX}{archive_hash}")


# 内部别名，保持与旧调用兼容
_get_archive_cache_dir = get_archive_cache_dir
_get_archive_temp_dir = get_archive_cache_dir  # 兼容旧函数名


# ============================================================================
# 内部工具
# ============================================================================

def _get_7z_path() -> str:
    """
    获取项目内嵌的 7z.exe 绝对路径

    基于 archive.py 位置推导：src/utils/ → src/ → 项目根 → bin/7z.exe
    """
    _dir = os.path.dirname(os.path.abspath(__file__))
    _project_root = os.path.dirname(os.path.dirname(_dir))
    return os.path.join(_project_root, "bin", "7z.exe")


def _list_cached_images(cache_dir: str) -> list:
    """
    递归列出缓存目录中的图片，返回相对路径列表（统一使用 / 分隔）。

    压缩包解压时保留内部目录结构（例如 CBZ 常见的“顶层文件夹”），
    因此缓存复用与文件列表都必须递归扫描，不能只看 cache_dir 顶层。
    """
    images = []
    if not os.path.isdir(cache_dir):
        return images

    for root, dirs, files in os.walk(cache_dir):
        # 跳过 macOS 资源叉目录
        dirs[:] = [d for d in dirs if d != '__MACOSX']
        for f in files:
            if f.startswith('.DS_Store'):
                continue
            if os.path.splitext(f)[1].lower() not in IMAGE_EXTS:
                continue
            full_path = os.path.join(root, f)
            if not os.path.isfile(full_path):
                continue
            rel = os.path.relpath(full_path, cache_dir).replace(os.sep, '/')
            images.append(rel)

    images.sort()
    return images


def _zip_image_names(zf: zipfile.ZipFile) -> list:
    """从 ZIP 成员名中筛出图片（跳过目录、__MACOSX 与 .DS_Store），按路径排序。"""
    names = []
    for name in zf.namelist():
        norm = name.replace('\\', '/')
        if norm.endswith('/'):
            continue

        parts = norm.split('/')
        if '__MACOSX' in parts:
            continue

        base = parts[-1]
        if base.startswith('.DS_Store'):
            continue

        if os.path.splitext(base)[1].lower() in IMAGE_EXTS:
            names.append(name)

    names.sort(key=lambda n: n.replace('\\', '/'))
    return names


# ============================================================================
# 压缩包检测
# ============================================================================

def is_archive(path: str) -> bool:
    """
    判断路径是否为支持的压缩包文件

    同时检查后缀和文件格式（防止改名欺骗）

    参数:
        path: 文件路径

    返回:
        bool: 是否为支持的压缩包
    """
    ext = os.path.splitext(path)[1].lower()
    if ext not in ARCHIVE_EXTS:
        return False

    if ext in ('.cbz', '.zip'):
        # zipfile 可验证 ZIP 格式完整性
        return zipfile.is_zipfile(path)

    if ext == '.cbr':
        # CBR 是 RAR 格式，Python 标准库无 RAR 检测手段
        # 只需确认文件存在，实际解压时 7z.exe 会校验格式
        return os.path.isfile(path)

    return False


def validate_archive(path: str) -> tuple:
    """
    打开压缩包前的统一校验。

    参数:
        path: 压缩包文件路径

    返回:
        tuple: (ok, error_message)
            - ok 为 True 时 error_message 为空字符串
            - ok 为 False 时 error_message 是可直接展示给用户的说明
    """
    if not os.path.exists(path):
        return False, f"文件不存在：{os.path.basename(path) or path}"
    if not os.path.isfile(path):
        return False, "目标不是文件。"

    ext = os.path.splitext(path)[1].lower()
    if ext not in ARCHIVE_EXTS:
        return False, (
            f"不支持的文件格式：{ext or '(无后缀)'}\n\n"
            f"当前仅支持 {SUPPORTED_ARCHIVE_LABEL} 漫画压缩包，或打开图片文件夹。"
        )

    if ext in ('.cbz', '.zip'):
        if not zipfile.is_zipfile(path):
            return False, (
                "不是有效的 ZIP/CBZ 压缩包。\n\n"
                "文件可能已损坏，或后缀与实际格式不符。"
            )
        try:
            with zipfile.ZipFile(path, 'r') as zf:
                if not _zip_image_names(zf):
                    return False, "压缩包中没有可识别的图片（支持 JPG / PNG / WebP / BMP）。"
        except (zipfile.BadZipFile, OSError) as e:
            return False, f"读取压缩包失败：{e}"
        return True, ""

    # .cbr：RAR 内容由 7z 引擎校验，这里先确认引擎存在
    if not os.path.exists(_get_7z_path()):
        return False, "CBR 支持依赖 bin/7z.exe，但该文件不存在。"
    return True, ""


# ============================================================================
# 统一解压入口
# ============================================================================

def extract_to_temp(archive_path: str) -> tuple:
    """
    将压缩包解压到项目本地缓存目录（<应用数据根>/cache/arc_<hash>/）

    落点为项目本地 cache/，不再写入系统 Temp。缓存目录可跨会话复用：
    二次打开同一压缩包时，若已有图片文件则跳过解压直接返回。

    根据后缀分发到 .cbz/.zip（zipfile）或 .cbr（7z.exe）处理路径。

    参数:
        archive_path: 压缩包文件路径

    返回:
        tuple: (cache_dir, image_files)
            - cache_dir: 项目缓存目录路径（跨会话持久保留）
            - image_files: 排序后的图片文件名列表

    异常:
        ValueError: 格式不支持或未找到图片
        RuntimeError: 7z.exe 缺失或执行超时
        OSError: 磁盘写入失败
    """
    ext = os.path.splitext(archive_path)[1].lower()

    # 复用检查：缓存目录已有图片（含嵌套目录）则跳过解压，直接返回
    cache_dir = _get_archive_cache_dir(archive_path)
    if os.path.isdir(cache_dir):
        existing = _list_cached_images(cache_dir)
        if existing:
            _logger.info(f"缓存目录复用，跳过解压: {os.path.basename(archive_path)} ({len(existing)} 张)")
            try:
                os.utime(cache_dir, None)
            except OSError:
                pass
            return cache_dir, existing

    if ext in ('.cbz', '.zip'):
        return _extract_zip(archive_path)

    if ext == '.cbr':
        return _extract_rar(archive_path)

    raise ValueError(f"不支持的压缩格式: {ext}")


# ============================================================================
# ZIP 解压（Python 标准库）
# ============================================================================

def _extract_zip(archive_path: str) -> tuple:
    """
    使用 zipfile 解压 .cbz / .zip 漫画压缩包

    处理流程：
    1. 校验 ZIP 格式
    2. 获取文件列表，过滤图片 + 排除垃圾文件
    3. 创建缓存目录，仅解压图片文件
    4. 返回 (缓存目录, 排序后的文件名列表)
    """
    if not zipfile.is_zipfile(archive_path):
        raise ValueError(f"不是有效的压缩包文件: {os.path.basename(archive_path)}")

    cache_dir = _get_archive_cache_dir(archive_path)
    # 若目录已存在但不包含有效图片（被 extract_to_temp 复用检查过滤），
    # 说明目录残留或不完整 → 清理后重建；正常复用已在入口处处理
    if os.path.isdir(cache_dir):
        shutil.rmtree(cache_dir, ignore_errors=True)
    os.makedirs(cache_dir, exist_ok=True)

    try:
        with zipfile.ZipFile(archive_path, 'r') as zf:
            image_files = _zip_image_names(zf)

            if not image_files:
                raise ValueError(f"压缩包中未找到图片: {os.path.basename(archive_path)}")

            for name in image_files:
                zf.extract(name, cache_dir)
                _restore_zip_mtime(zf, name, cache_dir)
    except Exception:
        # 解压中途失败不能留下半套图片，否则下一次会被缓存复用误判为有效
        shutil.rmtree(cache_dir, ignore_errors=True)
        raise

    return cache_dir, image_files


def _restore_zip_mtime(zf: zipfile.ZipFile, member_name: str, temp_dir: str) -> None:
    """
    将 ZIP 内文件的修改时间恢复为压缩包里记录的时间。

    这样重新打开同一个压缩包时，解压出来的图片 mtime 不会随当前时间变化，
    进而保证基于 image_path + mtime 的缓存 key 稳定。
    """
    try:
        info = zf.getinfo(member_name)
        extracted_path = os.path.join(temp_dir, member_name)
        if not os.path.exists(extracted_path):
            return

        # ZipInfo.date_time 是本地时间，精度到 2 秒，足够用于当前缓存 key。
        dt = info.date_time
        mtime = time.mktime((dt[0], dt[1], dt[2], dt[3], dt[4], dt[5], 0, 0, -1))
        os.utime(extracted_path, (mtime, mtime))
    except Exception as e:
        _logger.debug(f"_restore_zip_mtime failed for {member_name}: {e}")


# ============================================================================
# RAR 解压（内嵌 7z.exe）
# ============================================================================

def _extract_rar(archive_path: str) -> tuple:
    """
    使用项目内嵌 7z.exe 解压 .cbr (RAR) 漫画压缩包

    处理流程：
    1. 定位 7z.exe
    2. 用 "7z e" 扁平解压全部内容到项目缓存目录
    3. 遍历目录，收集图片文件（排除垃圾）
    4. 返回 (缓存目录, 排序后的文件名列表)

    错误处理：解压过程中的任何异常都会先清理缓存目录再向上抛出
    """
    seven_zip = _get_7z_path()
    if not os.path.exists(seven_zip):
        raise RuntimeError(
            f"7z 引擎未找到: {seven_zip}\n"
            "CBR 支持依赖 bin/7z.exe，请确保该文件存在"
        )

    archive_name = os.path.basename(archive_path)
    cache_dir = _get_archive_cache_dir(archive_path)
    # 若目录已存在但不包含有效图片 → 清理后重建
    if os.path.isdir(cache_dir):
        shutil.rmtree(cache_dir, ignore_errors=True)
    os.makedirs(cache_dir, exist_ok=True)

    # Windows 下隐藏 7z 的控制台窗口
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

    try:
        # "e" = Extract（扁平，不保留目录结构，文件名冲突时交互）
        # "-y" = 自动确认覆盖
        result = subprocess.run(
            [seven_zip, "e", archive_path, f"-o{cache_dir}", "-y"],
            capture_output=True, text=True, timeout=120,
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired:
        shutil.rmtree(cache_dir, ignore_errors=True)
        raise RuntimeError(f"解压超时: {archive_name}")
    except OSError as e:
        shutil.rmtree(cache_dir, ignore_errors=True)
        raise RuntimeError(f"无法启动 7z.exe: {e}")

    # 检查 7z 退出码（非 0 表示失败）
    if result.returncode != 0:
        shutil.rmtree(cache_dir, ignore_errors=True)
        stderr = result.stderr.strip() or result.stdout.strip() or "未知错误"
        raise ValueError(f"解压失败: {archive_name}\n{stderr}")

    # 收集解压后的图片文件
    image_files = []
    for f in sorted(os.listdir(cache_dir)):
        full_path = os.path.join(cache_dir, f)
        if not os.path.isfile(full_path):
            continue
        _, ext = os.path.splitext(f)
        if ext.lower() in IMAGE_EXTS:
            if not f.startswith('.DS_Store'):
                image_files.append(f)

    if not image_files:
        shutil.rmtree(cache_dir, ignore_errors=True)
        raise ValueError(f"压缩包中未找到图片: {archive_name}")

    return cache_dir, image_files


# ============================================================================
# 缓存生命周期管理与容量统计 (v3.2.0)
# ============================================================================

DEFAULT_MAX_ARCHIVES = 3
DEFAULT_MAX_CACHE_BYTES = 1500 * 1024 * 1024  # 1.5 GB


def format_bytes(size_bytes: int) -> str:
    """格式化字节数为可读字符串"""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    elif size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.1f} MB"
    else:
        return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"


def get_dir_size(path: str) -> int:
    """递归计算目录总大小（字节）"""
    total = 0
    if not os.path.isdir(path):
        return 0
    try:
        for root, _, files in os.walk(path):
            for f in files:
                fp = os.path.join(root, f)
                try:
                    total += os.path.getsize(fp)
                except OSError:
                    pass
    except OSError:
        pass
    return total


def get_storage_stats() -> dict:
    """
    统计并返回当前解压图片缓存和翻译文本数据库的存储状态
    """
    cache_root = get_project_cache_dir()
    arc_count = 0
    arc_bytes = 0

    if os.path.isdir(cache_root):
        try:
            for entry in os.scandir(cache_root):
                if entry.is_dir() and entry.name.startswith(ARC_CACHE_PREFIX):
                    arc_count += 1
                    arc_bytes += get_dir_size(entry.path)
        except OSError as e:
            _logger.warning(f"统计缓存目录异常: {e}")

    # 统计 SQLite 翻译数据库
    app_root = get_app_root()
    db_path = os.path.join(app_root, "translation_cache.db")
    trans_count = 0
    trans_bytes = 0

    if os.path.exists(db_path):
        try:
            trans_bytes += os.path.getsize(db_path)
            for ext in ("-wal", "-shm"):
                aux = db_path + ext
                if os.path.exists(aux):
                    trans_bytes += os.path.getsize(aux)

            import sqlite3
            conn = sqlite3.connect(db_path, timeout=1.0)
            cursor = conn.cursor()
            cursor.execute("SELECT count(*) FROM translations")
            row = cursor.fetchone()
            if row:
                trans_count = row[0]
            conn.close()
        except Exception as e:
            _logger.debug(f"读取翻译缓存统计失败: {e}")

    return {
        "archive_count": arc_count,
        "archive_bytes": arc_bytes,
        "archive_human": format_bytes(arc_bytes),
        "translation_count": trans_count,
        "translation_bytes": trans_bytes,
        "translation_human": format_bytes(trans_bytes),
    }


def prune_archive_caches(
    active_source_path: str = None,
    max_archives: int = DEFAULT_MAX_ARCHIVES,
    max_total_bytes: int = DEFAULT_MAX_CACHE_BYTES
) -> int:
    """
    综合执行解压缓存生命周期治理：【孤儿清理】 + 【LRU 配额淘汰】

    参数:
        active_source_path: 当前正在阅读的漫画路径（若存在则绝对保护，绝不删除）
        max_archives: 最多保留的最近解压漫画本数（默认 3 本）
        max_total_bytes: 允许占用的总字节数上限（默认 1.5 GB）

    返回:
        int: 释放的字节总数
    """
    cache_root = get_project_cache_dir()
    if not os.path.isdir(cache_root):
        return 0

    # 1. 计算保护目录（当前活动漫画）
    protected_dir = None
    if active_source_path and is_archive(active_source_path):
        protected_dir = os.path.normcase(os.path.abspath(get_archive_cache_dir(active_source_path)))

    # 2. 读取白名单（近期阅读列表中且磁盘上原文件仍存在的压缩包）
    from utils.config import load_config
    cfg = load_config()
    recent = cfg.get("recent_folders", [])
    valid_arc_dirs = set()
    if protected_dir:
        valid_arc_dirs.add(protected_dir)

    for p in recent:
        if is_archive(p) and os.path.exists(p):
            valid_arc_dirs.add(os.path.normcase(os.path.abspath(get_archive_cache_dir(p))))

    # 3. 扫描 cache_root 下所有的 arc_* 目录
    arc_dirs = []
    try:
        for entry in os.scandir(cache_root):
            if entry.is_dir() and entry.name.startswith(ARC_CACHE_PREFIX):
                arc_dirs.append(os.path.normcase(os.path.abspath(entry.path)))
    except OSError as e:
        _logger.warning(f"扫描缓存目录失败: {e}")
        return 0

    dirs_to_delete = set()
    valid_entries = []  # [(path, mtime, size, is_protected)]

    for d in arc_dirs:
        is_protected = (protected_dir is not None and d == protected_dir)
        if is_protected:
            try:
                mtime = os.path.getmtime(d)
                size = get_dir_size(d)
                valid_entries.append((d, mtime, size, True))
            except OSError:
                pass
            continue

        # 检查是否为孤儿（不在白名单中）
        if d not in valid_arc_dirs:
            dirs_to_delete.add(d)
            continue

        # 白名单内的有效目录
        try:
            mtime = os.path.getmtime(d)
            size = get_dir_size(d)
            valid_entries.append((d, mtime, size, False))
        except OSError:
            dirs_to_delete.add(d)

    # 4. LRU 检查（按 mtime 倒序，最新的排前面）
    valid_entries.sort(key=lambda x: x[1], reverse=True)

    kept_count = 0
    kept_bytes = 0
    for path, mtime, size, is_prot in valid_entries:
        if is_prot:
            kept_count += 1
            kept_bytes += size
            continue

        # 如果数量超标或总容量超标，淘汰该目录
        if kept_count >= max_archives or (kept_bytes + size > max_total_bytes and kept_count >= 1):
            dirs_to_delete.add(path)
        else:
            kept_count += 1
            kept_bytes += size

    # 5. 执行删除
    released_bytes = 0
    for d in dirs_to_delete:
        if protected_dir and d == protected_dir:
            continue
        try:
            d_size = get_dir_size(d)
            shutil.rmtree(d, ignore_errors=True)
            released_bytes += d_size
            _logger.info(f"prune_archive_caches: 已清理缓存目录 {os.path.basename(d)} ({format_bytes(d_size)})")
        except Exception as e:
            _logger.warning(f"prune_archive_caches: 清理失败 {d}: {e}")

    if released_bytes > 0:
        _logger.info(f"prune_archive_caches: 共释放 {format_bytes(released_bytes)}")

    return released_bytes


def clear_all_archive_cache(keep_active_path: str = None) -> int:
    """
    清空全部压缩包图片缓存（支持保护当前活动漫画）

    参数:
        keep_active_path: 当前正在阅读的漫画路径（若存在则保护其解压目录）

    返回:
        int: 释放的字节总数
    """
    cache_root = get_project_cache_dir()
    if not os.path.isdir(cache_root):
        return 0

    protected_dir = None
    if keep_active_path and is_archive(keep_active_path):
        protected_dir = os.path.normcase(os.path.abspath(get_archive_cache_dir(keep_active_path)))

    released_bytes = 0
    try:
        for entry in os.scandir(cache_root):
            if entry.is_dir() and entry.name.startswith(ARC_CACHE_PREFIX):
                d = os.path.normcase(os.path.abspath(entry.path))
                if protected_dir and d == protected_dir:
                    continue
                d_size = get_dir_size(d)
                shutil.rmtree(d, ignore_errors=True)
                released_bytes += d_size
                _logger.info(f"clear_all_archive_cache: 已清理 {entry.name} ({format_bytes(d_size)})")
    except OSError as e:
        _logger.warning(f"clear_all_archive_cache 异常: {e}")

    return released_bytes

