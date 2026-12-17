#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BubbleTrans - 批量翻译管理器

实现多页批量翻译：分块调度、Worker 池、进度追踪、暂停/取消。
支持按页码范围分块并发翻译，结果自动写入缓存。
"""

import os
import time
import threading
import logging

from PyQt6.QtCore import QObject, pyqtSignal, QThread
from PyQt6.QtWidgets import QApplication

from utils.config import load_config

_logger = logging.getLogger("BubbleTrans")

CHUNK_SIZE = 5   # 每块页数
MAX_RANGE = 50   # 单次最大翻译页数
RETRY_DELAY = 1.5  # 失败页重试前等待秒数（给限流留出恢复时间）


class BatchTranslationManager(QObject):
    """批量翻译管理器：分块调度 + Worker 池 + 进度追踪

    在 start() 调用线程同步执行分块循环，但通过高频 processEvents()
    保持 UI 响应。TranslationWorker 本身在独立 QThread 中运行，
    因此翻译过程不阻塞主线程。
    """

    # 信号
    progress_updated = pyqtSignal(int, int)    # (completed, total)
    batch_finished = pyqtSignal(int, int)      # (success, failed)
    batch_failed_pages = pyqtSignal(list)      # [(page_number_1based, error_msg), ...]
    batch_paused = pyqtSignal()
    batch_resumed = pyqtSignal()

    def __init__(self, translation_cache, max_concurrent=2, parent=None):
        super().__init__(parent)
        self._cache = translation_cache
        self._max_concurrent = max_concurrent
        self._workers = []
        self._paused = False
        self._cancelled = False
        self._completed = 0
        self._failed = 0
        self._total = 0
        self._context_engine = None
        self._failed_pages = []   # [(页码, 失败原因)]

    def set_context_engine(self, engine):
        """设置上下文引擎（PDR-03 提供）"""
        self._context_engine = engine

    # ===================== 核心操作 =====================

    def start(self, file_paths, start_page, end_page):
        """启动批量翻译（同步执行，高频 pump 事件保持 UI 响应）"""
        if not file_paths:
            return

        self._completed = 0
        self._failed = 0
        self._total = len(file_paths)
        self._cancelled = False
        self._paused = False
        self._failed_pages = []

        # 分块
        chunks = []
        for i in range(0, self._total, CHUNK_SIZE):
            chunk_paths = file_paths[i:i + CHUNK_SIZE]
            chunk_start_page = start_page + i
            chunks.append((chunk_paths, chunk_start_page))

        for chunk_paths, chunk_start_page in chunks:
            # 暂停检查
            while self._paused and not self._cancelled:
                QApplication.processEvents()
                QThread.msleep(50)

            if self._cancelled:
                break

            # 构建上下文
            context = None
            if self._context_engine:
                try:
                    folder = os.path.dirname(chunk_paths[0])
                    long_context = bool(load_config().get("supports_long_context", False))
                    context = self._context_engine.build_context(
                        folder,
                        chunk_start_page,
                        window_size=20 if long_context else 5,
                        max_chars=4000 if long_context else 800,
                    )
                except Exception:
                    pass

            # 本块内 路径 → 块内偏移（image_path 理论可能重复，用显式映射保证页码正确）
            path_offsets = {}
            for idx, p in enumerate(chunk_paths):
                path_offsets.setdefault(p, idx)

            # 处理当前块（内部已对失败页做一次重试）
            results, errors = self._process_chunk(chunk_paths, chunk_start_page, context=context)

            # 写入缓存 + 更新进度
            for path, result in results.items():
                # 用显式映射取页码：image_path 在极端情况下可能重复，list.index() 会取到第一个
                offset = path_offsets.get(path, 0)
                if result is not None:
                    origin, translated, summary = result
                    self._write_cache(path, chunk_start_page + offset, origin, translated, summary)
                    self._completed += 1
                else:
                    self._failed += 1
                    self._failed_pages.append(
                        (chunk_start_page + offset + 1,
                         os.path.basename(path),
                         errors.get(path, "翻译失败或返回内容为空"))
                    )

            self.progress_updated.emit(self._completed, self._total)
            QApplication.processEvents()  # 让 UI 立即刷新进度条

            if self._cancelled:
                break

        self.progress_updated.emit(self._completed, self._total)
        if self._failed_pages:
            self.batch_failed_pages.emit(list(self._failed_pages))
        self.batch_finished.emit(self._completed, self._failed)

    def pause(self):
        self._paused = True
        self.batch_paused.emit()

    def resume(self):
        self._paused = False
        self.batch_resumed.emit()

    def cancel(self):
        self._cancelled = True
        for w in self._workers:
            if w.isRunning():
                w.terminate()
                w.wait(500)
        self._workers.clear()

    def is_running(self):
        """start() 是同步的，返回 True 仅当未取消且未完成"""
        return not self._cancelled and self._completed < self._total

    def is_paused(self):
        return self._paused

    def progress(self):
        return (self._completed, self._total)

    # ===================== 内部方法 =====================

    def _write_cache(self, image_path, page_index, origin, translated, summary):
        """写入缓存（静默，不输出 INFO 日志避免批量 I/O 卡顿）"""
        try:
            mtime = os.path.getmtime(image_path)
            self._cache.set(image_path, mtime, {
                "original": origin,
                "translated": translated,
                "summary": summary,
            }, page_index=page_index)
        except Exception:
            pass

    def _process_chunk(self, chunk_paths, chunk_start_page, context=None, allow_retry=True):
        """组内并发翻译：启动所有 worker，高频 poll 等待完成。

        context 为本 chunk 共享的前情提要文本（通常来自上一 chunk 已写入缓存的 plot）。
        同 chunk 内页面并发执行，因此共用块开始前构建好的同一份上下文。

        参数:
            allow_retry: 本块结束后是否对失败页做一次整块重试。
                         重试块自身传 False，避免无限递归重试。

        返回:
            (results, errors) 二元组
            - results: {image_path: (origin, translated, summary) | None}
            - errors:  {image_path: 失败原因}（仅失败页）
        """
        from engine.workers import TranslationWorker

        workers = []
        results = {}
        errors = {}
        lock = threading.Lock()
        completed_count = [0]
        total = len(chunk_paths)
        event = threading.Event()

        def on_page_done(path, origin, translated, summary):
            with lock:
                results[path] = (origin, translated, summary)
                completed_count[0] += 1
                if completed_count[0] == total:
                    event.set()

        def on_page_error(path, error_msg):
            with lock:
                results[path] = None
                errors[path] = error_msg
                completed_count[0] += 1
                if completed_count[0] == total:
                    event.set()

        for path in chunk_paths:
            # 必须传入 context，否则「启用上下文连贯」只构建不注入
            worker = TranslationWorker(path, context=context)
            worker.finished.connect(
                lambda o, t, s, p=path: on_page_done(p, o, t, s)
            )
            worker.error.connect(
                lambda e, p=path: on_page_error(p, e)
            )
            workers.append(worker)

        self._workers = workers

        for w in workers:
            w.start()

        # 高频 poll（每 20ms），保证 UI 流畅
        deadline = time.time() + 300
        while time.time() < deadline:
            if event.wait(timeout=0.02):
                break
            QApplication.processEvents()
            if self._cancelled:
                for w in workers:
                    if w.isRunning():
                        w.terminate()
                        w.wait(500)
                break

        # 补记超时/取消导致的未回调页面：不能留下既无结果也无错误的幽灵条目
        with lock:
            for path in chunk_paths:
                if path not in results:
                    results[path] = None
                    errors[path] = "翻译超时或已取消"

        # 清理
        for w in workers:
            w.deleteLater()
        self._workers = []

        failed = [p for p in chunk_paths if results.get(p) is None]
        if failed:
            for p in failed:
                _logger.warning(
                    f"批量翻译本页失败: {os.path.basename(p)} — {errors.get(p, '未知原因')}"
                )

        # 失败页重试一次（通常是并发限流或模型输出被截断，隔一会儿重发即可成功）
        if failed and allow_retry and not self._cancelled:
            _logger.info(f"批量翻译重试 {len(failed)} 页（等待 {RETRY_DELAY}s 后重发）")
            QThread.msleep(int(RETRY_DELAY * 1000))
            QApplication.processEvents()
            retry_results, retry_errors = self._process_chunk(
                failed, chunk_start_page, context=context, allow_retry=False
            )
            for path, result in retry_results.items():
                if result is not None:
                    results[path] = result
                    errors.pop(path, None)
                else:
                    errors[path] = retry_errors.get(path, errors.get(path, "翻译失败"))

        return results, errors
