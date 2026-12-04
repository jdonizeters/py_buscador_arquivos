"""Serviço do Buscador de Arquivos."""

from __future__ import annotations

import ctypes
import datetime
import os
from pathlib import Path
from typing import Callable

CHAVE = "buscador_arquivos"
TITULO = "Buscador de Arquivos"
BATCH_SIZE = 250
CONTENT_MAX_BYTES = 10 * 1024 * 1024
CONTENT_CHUNK = 64 * 1024
PROGRESS_INTERVAL = 100


def normalizar_extensoes(valor: str) -> list[str]:
    extensoes: list[str] = []
    for extensao in valor.split(";"):
        extensao = extensao.strip().lower()
        if extensao:
            extensoes.append(extensao if extensao.startswith(".") else f".{extensao}")
    return extensoes


def split_size(size_in_bytes: int | float) -> tuple[str, str]:
    val = float(size_in_bytes)
    for unit in ["Bytes", "KB", "MB", "GB", "TB"]:
        if val < 1024.0 or unit == "TB":
            return (f"{int(val)}", unit) if unit == "Bytes" else (f"{val:.2f}", unit)
        val /= 1024.0
    return f"{val:.2f}", "TB"


def check_text_in_file(filepath: str, needle_lower: str) -> bool:
    if not needle_lower:
        return True
    try:
        size = os.path.getsize(filepath)
        if size > CONTENT_MAX_BYTES:
            return False
        nlen = len(needle_lower)
        tail = ""
        with open(filepath, "rb") as f:
            first = f.read(CONTENT_CHUNK)
            if not first:
                return False
            if b"\x00" in first[:8192]:
                return False
            chunk = first.decode("utf-8", errors="ignore").lower()
            if needle_lower in chunk:
                return True
            tail = chunk[-(nlen - 1):] if nlen > 1 else ""
            while True:
                data = f.read(CONTENT_CHUNK)
                if not data:
                    break
                chunk = data.decode("utf-8", errors="ignore").lower()
                buf = tail + chunk
                if needle_lower in buf:
                    return True
                tail = chunk[-(nlen - 1):] if nlen > 1 else ""
        return False
    except Exception:
        return False


def mover_para_lixeira(paths: list[str]) -> tuple[bool, str]:
    if os.name != "nt":
        return False, "Mover para Lixeira via shell está disponível apenas no Windows."
    try:
        from ctypes import wintypes

        FO_DELETE = 3
        FOF_ALLOWUNDO = 0x0040
        FOF_NOCONFIRMATION = 0x0010
        FOF_SILENT = 0x0004
        FOF_NOERRORUI = 0x0400

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [
                ("hwnd", wintypes.HWND),
                ("wFunc", wintypes.UINT),
                ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR),
                ("fFlags", ctypes.c_uint),
                ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", wintypes.LPCWSTR),
            ]

        from_buf = "\0".join(paths) + "\0\0"
        op = SHFILEOPSTRUCTW()
        op.hwnd = 0
        op.wFunc = FO_DELETE
        op.pFrom = from_buf
        op.pTo = None
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        op.fAnyOperationsAborted = False
        op.hNameMappings = None
        op.lpszProgressTitle = None
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if res != 0 or op.fAnyOperationsAborted:
            return False, f"Falha ao mover para a Lixeira (código {res}, abortado={bool(op.fAnyOperationsAborted)})."
        return True, ""
    except Exception as e:
        return False, str(e)


def buscar_arquivos(
    root_dir: str,
    *,
    extensoes: list[str],
    name_parts: list[str],
    content_text: str,
    min_access_days: float | None,
    date_filter_type: str,
    date_from: datetime.datetime | None,
    date_to: datetime.datetime | None,
    stop_event,
    on_batch: Callable[[list[dict]], None],
    on_progress: Callable[[int, int], None],
) -> tuple[int, bool, int]:
    now = datetime.datetime.now().timestamp()
    count = 0
    processados = 0
    total = 0
    ultimo_progresso = 0
    interrupted = False
    perm_denied = 0
    batch: list[dict] = []
    concluido = False

    def flush() -> None:
        nonlocal batch
        if batch:
            on_batch(list(batch))
            batch = []

    def progresso_parcial(*, forcar: bool = False, busca_concluida: bool = False) -> None:
        nonlocal ultimo_progresso
        if not forcar and processados - ultimo_progresso < PROGRESS_INTERVAL:
            return
        progresso_total = max(total, processados)
        if not busca_concluida and processados >= progresso_total:
            progresso_total = processados + 1
        on_progress(processados, progresso_total)
        ultimo_progresso = processados

    def scan_dir(path: str, process_files: bool) -> bool:
        nonlocal count, processados, total, interrupted, perm_denied
        if stop_event.is_set():
            interrupted = True
            return False
        try:
            with os.scandir(path) as it:
                for entry in it:
                    if stop_event.is_set():
                        interrupted = True
                        return False
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if not scan_dir(entry.path, process_files):
                                return False
                            continue
                    except (PermissionError, OSError):
                        if process_files:
                            perm_denied += 1
                        else:
                            total += 1
                        if process_files:
                            processados += 1
                            progresso_parcial()
                        continue

                    if not process_files:
                        total += 1
                        continue

                    processados += 1
                    file = entry.name
                    file_ext = os.path.splitext(file)[1].lower()
                    if extensoes and file_ext not in extensoes:
                        progresso_parcial()
                        continue
                    if name_parts and not any(part in file.lower() for part in name_parts):
                        progresso_parcial()
                        continue
                    try:
                        stats = entry.stat(follow_symlinks=False)
                    except (PermissionError, FileNotFoundError, OSError):
                        perm_denied += 1
                        progresso_parcial()
                        continue

                    days_since_access = int((now - stats.st_atime) / 86400)
                    if min_access_days is not None and days_since_access < min_access_days:
                        progresso_parcial()
                        continue

                    if date_filter_type != "Desativado":
                        target_ts = stats.st_mtime if date_filter_type == "Data de Modificação" else stats.st_ctime
                        target_dt = datetime.datetime.fromtimestamp(target_ts)
                        if date_from and target_dt < date_from:
                            progresso_parcial()
                            continue
                        if date_to and target_dt > date_to:
                            progresso_parcial()
                            continue

                    if content_text and not check_text_in_file(entry.path, content_text):
                        progresso_parcial()
                        continue

                    size_num, size_unit = split_size(stats.st_size)
                    item = {
                        "name": file, "ext": file_ext, "path": os.path.dirname(entry.path),
                        "full_path": entry.path, "size_num": size_num, "size_unit": size_unit,
                        "size_bytes": stats.st_size,
                        "created": datetime.datetime.fromtimestamp(stats.st_ctime).strftime("%Y-%m-%d %H:%M:%S"),
                        "modified": datetime.datetime.fromtimestamp(stats.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                        "accessed": datetime.datetime.fromtimestamp(stats.st_atime).strftime("%Y-%m-%d %H:%M:%S"),
                        "days_accessed": days_since_access,
                    }
                    batch.append(item)
                    count += 1
                    if len(batch) >= BATCH_SIZE:
                        flush()
                    progresso_parcial()
        except (PermissionError, OSError):
            if process_files:
                perm_denied += 1
        return not interrupted

    try:
        try:
            scan_dir(root_dir, process_files=False)
        finally:
            on_progress(0, total)
            ultimo_progresso = 0
        if not interrupted:
            scan_dir(root_dir, process_files=True)
        flush()
        concluido = not interrupted
    finally:
        progresso_parcial(forcar=True, busca_concluida=concluido)
    return count, interrupted, perm_denied