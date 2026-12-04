#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Aplicativo independente: Buscador de Arquivos."""

from __future__ import annotations

import json
import os
import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import sys

import customtkinter as ctk

AQUI = Path(__file__).resolve().parent
if str(AQUI) not in sys.path:
    sys.path.insert(0, str(AQUI))

import servico as svc  # noqa: E402

ARQUIVO_CONFIG = AQUI / "buscador_config.json"
ALTURA_BOTAO = 34


def carregar_prefs() -> dict:
    try:
        if ARQUIVO_CONFIG.exists():
            return json.loads(ARQUIVO_CONFIG.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def salvar_prefs(dados: dict) -> None:
    try:
        ARQUIVO_CONFIG.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


class BuscadorArquivosApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(svc.TITULO)
        self.geometry("1200x720")
        self.minsize(1000, 620)
        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")

        self._queue: queue.Queue = queue.Queue()
        self._stop_event = threading.Event()
        self._search_thread: threading.Thread | None = None
        self._polling: str | None = None
        self._fechado = False
        self._row_data: dict[str, dict] = {}
        self._search_results: list[dict] = []
        self._perm_denied = 0
        self._search_start = 0.0
        self._progress_processed = 0
        self._progress_total = 0
        self._progress_indeterminate = False

        self._build()
        self._aplicar_tema_ttk()
        self._load_prefs()
        self._polling = self.after(120, self._drain_queue)

    def _build(self):
        self.main = ctk.CTkFrame(self, fg_color="transparent")
        self.main.pack(fill=tk.BOTH, expand=True, padx=12, pady=(12, 8))
        self.main.grid_columnconfigure(0, weight=1)
        self.main.grid_rowconfigure(1, weight=1)

        filtros = ctk.CTkFrame(self.main)
        filtros.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        for c in (1, 3):
            filtros.grid_columnconfigure(c, weight=1)

        ctk.CTkLabel(filtros, text="Pasta Inicial:").grid(row=0, column=0, padx=10, pady=5, sticky="w")
        self.entry_path = ctk.CTkEntry(filtros, height=ALTURA_BOTAO)
        self.entry_path.grid(row=0, column=1, columnspan=2, padx=5, pady=5, sticky="ew")
        ctk.CTkButton(filtros, text="Procurar...", width=100, height=ALTURA_BOTAO, command=self._browse_folder).grid(row=0, column=3, padx=10, pady=5, sticky="w")

        ctk.CTkLabel(filtros, text="Nome contém (;):").grid(row=1, column=0, padx=10, pady=5, sticky="w")
        self.entry_filename = ctk.CTkEntry(filtros, height=ALTURA_BOTAO)
        self.entry_filename.grid(row=1, column=1, padx=5, pady=5, sticky="ew")
        ctk.CTkLabel(filtros, text="Extensões (;):").grid(row=1, column=2, padx=10, pady=5, sticky="w")
        self.entry_ext = ctk.CTkEntry(filtros, height=ALTURA_BOTAO)
        self.entry_ext.grid(row=1, column=3, padx=5, pady=5, sticky="ew")

        ctk.CTkLabel(filtros, text="Texto no conteúdo:").grid(row=2, column=0, padx=10, pady=5, sticky="w")
        self.entry_content = ctk.CTkEntry(filtros, height=ALTURA_BOTAO)
        self.entry_content.grid(row=2, column=1, padx=5, pady=5, sticky="ew")
        ctk.CTkLabel(filtros, text="Sem acesso há (dias):").grid(row=2, column=2, padx=10, pady=5, sticky="w")
        self.entry_access_days = ctk.CTkEntry(filtros, height=ALTURA_BOTAO)
        self.entry_access_days.grid(row=2, column=3, padx=5, pady=5, sticky="ew")

        ctk.CTkLabel(filtros, text="Filtro de Data:").grid(row=3, column=0, padx=10, pady=5, sticky="w")
        self.combo_date_type = ctk.CTkOptionMenu(filtros, values=["Desativado", "Data de Modificação", "Data de Criação"], height=ALTURA_BOTAO)
        self.combo_date_type.grid(row=3, column=1, padx=5, pady=5, sticky="ew")
        date_box = ctk.CTkFrame(filtros, fg_color="transparent")
        date_box.grid(row=3, column=2, columnspan=2, padx=10, pady=5, sticky="w")
        ctk.CTkLabel(date_box, text="De:").pack(side=tk.LEFT, padx=2)
        self.entry_date_from = ctk.CTkEntry(date_box, width=110, placeholder_text="AAAA-MM-DD", height=ALTURA_BOTAO)
        self.entry_date_from.pack(side=tk.LEFT, padx=2)
        ctk.CTkLabel(date_box, text="Até:").pack(side=tk.LEFT, padx=2)
        self.entry_date_to = ctk.CTkEntry(date_box, width=110, placeholder_text="AAAA-MM-DD", height=ALTURA_BOTAO)
        self.entry_date_to.pack(side=tk.LEFT, padx=2)

        btns = ctk.CTkFrame(filtros, fg_color="transparent")
        btns.grid(row=4, column=0, columnspan=4, padx=10, pady=10, sticky="ew")
        self.btn_search = ctk.CTkButton(btns, text="Iniciar Busca", height=ALTURA_BOTAO, command=self._start_search)
        self.btn_search.pack(side=tk.LEFT, padx=4)
        self.btn_stop = ctk.CTkButton(btns, text="Interromper", height=ALTURA_BOTAO, state="disabled", command=self._stop_search)
        self.btn_stop.pack(side=tk.LEFT, padx=4)
        ctk.CTkButton(btns, text="Exportar", height=ALTURA_BOTAO, command=self._export_results).pack(side=tk.LEFT, padx=4)
        ctk.CTkButton(btns, text="Limpar", height=ALTURA_BOTAO, command=self._clear_filters).pack(side=tk.LEFT, padx=4)
        ctk.CTkButton(btns, text="Fechar", height=ALTURA_BOTAO, fg_color="#6b7280", hover_color="#4b5563", command=self.destroy).pack(side=tk.LEFT, padx=4)

        progress_box = ctk.CTkFrame(filtros, fg_color="transparent")
        progress_box.grid(row=5, column=0, columnspan=4, padx=14, pady=(0, 10), sticky="ew")
        progress_box.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(progress_box, text="Progresso:").grid(row=0, column=0, padx=(0, 10), sticky="w")
        self.progress = ctk.CTkProgressBar(progress_box, height=12, mode="determinate")
        self.progress.grid(row=0, column=1, sticky="ew")
        self.lbl_progress = ctk.CTkLabel(progress_box, text="0 / 0", width=90, anchor="e")
        self.lbl_progress.grid(row=0, column=2, padx=(10, 0), sticky="e")
        self.progress.set(0)

        table_box = ctk.CTkFrame(self.main)
        table_box.grid(row=1, column=0, sticky="nsew")
        table_box.grid_rowconfigure(0, weight=1)
        table_box.grid_columnconfigure(0, weight=1)
        cols = ("name", "ext", "path", "size_num", "size_unit", "created", "modified", "accessed", "days_accessed")
        self.tree = ttk.Treeview(table_box, columns=cols, show="headings", selectmode="extended")
        headings = [("name", "Nome", "w", 220), ("ext", "Ext.", "center", 70), ("path", "Pasta", "w", 320), ("size_num", "Tamanho", "e", 80), ("size_unit", "Un.", "center", 60), ("created", "Criação", "center", 130), ("modified", "Modificação", "center", 130), ("accessed", "Acesso", "center", 130), ("days_accessed", "Dias s/ acesso", "center", 100)]
        for col, text, anchor, width in headings:
            self.tree.heading(col, text=text, command=lambda c=col: self._sort_column(c, False))
            self.tree.column(col, width=width, anchor=anchor)
        vsb = ttk.Scrollbar(table_box, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(table_box, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(8, 0), pady=8)
        vsb.grid(row=0, column=1, sticky="ns", pady=8)
        hsb.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 8))
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Button-3>", self._on_menu)
        self._menu = tk.Menu(self, tearoff=0)
        self._menu.add_command(label="Abrir arquivo", command=self._open_selected_file)
        self._menu.add_command(label="Abrir pasta", command=self._open_selected_folder)
        self._menu.add_separator()
        self._menu.add_command(label="Copiar caminho completo", command=self._copy_selected_path)
        self._menu.add_command(label="Mover para Lixeira...", command=self._move_selected_to_recycle_bin)

        self.lbl_status = ctk.CTkLabel(self.main, text="Pronto.", anchor="w")
        self.lbl_status.grid(row=2, column=0, sticky="ew", pady=(8, 0))

    def _aplicar_tema_ttk(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

    def _load_prefs(self):
        prefs = carregar_prefs()
        self.entry_path.insert(0, prefs.get("ultima_pasta", os.getcwd()))
        self.entry_ext.insert(0, prefs.get("extensoes", ""))
        self.entry_filename.insert(0, prefs.get("nomes", ""))

    def _save_prefs(self):
        salvar_prefs({
            "ultima_pasta": self.entry_path.get().strip(),
            "extensoes": self.entry_ext.get().strip(),
            "nomes": self.entry_filename.get().strip(),
        })

    def _browse_folder(self):
        selected = filedialog.askdirectory(parent=self)
        if selected:
            self.entry_path.delete(0, tk.END)
            self.entry_path.insert(0, os.path.normpath(selected))

    def _clear_filters(self):
        for e in (self.entry_filename, self.entry_ext, self.entry_content, self.entry_access_days, self.entry_date_from, self.entry_date_to):
            e.delete(0, tk.END)
        self.combo_date_type.set("Desativado")

    def _start_search(self):
        root_dir = self.entry_path.get().strip()
        if not root_dir or not os.path.isdir(root_dir):
            messagebox.showerror("Erro", "Selecione um diretório válido.", parent=self)
            return
        if self._search_thread and self._search_thread.is_alive():
            return
        self._save_prefs()
        self._stop_event.clear()
        self._perm_denied = 0
        self._search_results.clear()
        self._row_data.clear()
        self.tree.delete(*self.tree.get_children())
        self._progress_processed = 0
        self._progress_total = 0
        self._stop_progress_animation()
        self.progress.set(0)
        self.lbl_progress.configure(text="0 / 0")
        self.btn_search.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self._search_start = time.time()
        self.lbl_status.configure(text="Preparando busca...")

        extensions = svc.normalizar_extensoes(self.entry_ext.get())
        name_parts = [n.strip().lower() for n in self.entry_filename.get().split(";") if n.strip()]
        content_text = self.entry_content.get().strip().lower()
        min_access_days = None
        if self.entry_access_days.get().strip():
            try:
                min_access_days = float(self.entry_access_days.get().strip())
            except ValueError:
                messagebox.showerror("Erro", "O campo 'Sem acesso há (dias)' deve ser numérico.", parent=self)
                self.btn_search.configure(state="normal")
                self.btn_stop.configure(state="disabled")
                return
        date_filter_type = self.combo_date_type.get()
        date_from = date_to = None
        if date_filter_type != "Desativado":
            try:
                if self.entry_date_from.get().strip():
                    date_from = datetime.strptime(self.entry_date_from.get().strip(), "%Y-%m-%d")
                if self.entry_date_to.get().strip():
                    date_to = datetime.strptime(self.entry_date_to.get().strip(), "%Y-%m-%d").replace(hour=23, minute=59, second=59)
            except ValueError:
                messagebox.showerror("Erro", "Formato de data inválido. Use AAAA-MM-DD.", parent=self)
                self.btn_search.configure(state="normal")
                self.btn_stop.configure(state="disabled")
                return

        self.lbl_status.configure(text="Contando arquivos...")
        self.progress.configure(mode="indeterminate")
        self.progress.set(0)
        self.progress.start()
        self._progress_indeterminate = True

        def worker():
            try:
                count, interrupted, denied = svc.buscar_arquivos(
                    root_dir, extensoes=extensions, name_parts=name_parts, content_text=content_text,
                    min_access_days=min_access_days, date_filter_type=date_filter_type, date_from=date_from, date_to=date_to,
                    stop_event=self._stop_event,
                    on_batch=lambda items: self._queue.put(("batch", items)),
                    on_progress=lambda processed, total: self._queue.put(("progress", processed, total)),
                )
                self._queue.put(("done", count, interrupted, denied))
            except Exception as e:
                self._queue.put(("error", str(e)))

        self._search_thread = threading.Thread(target=worker, daemon=True)
        self._search_thread.start()

    def _stop_search(self):
        self._stop_event.set()
        self._stop_progress_animation()
        self.lbl_status.configure(text="Interrompendo...")

    def _stop_progress_animation(self):
        self.progress.stop()
        self.progress.configure(mode="determinate")
        self._progress_indeterminate = False

    def _drain_queue(self):
        if self._fechado:
            return
        try:
            while True:
                kind, *payload = self._queue.get_nowait()
                if kind == "batch":
                    for item in payload[0]:
                        self._search_results.append(item)
                        iid = self.tree.insert("", tk.END, values=(item["name"], item["ext"], item["path"], item["size_num"], item["size_unit"], item["created"], item["modified"], item["accessed"], item["days_accessed"]))
                        self._row_data[iid] = item
                elif kind == "progress":
                    processed, total = payload
                    if self._progress_indeterminate:
                        self._stop_progress_animation()
                    self._progress_processed = processed
                    self._progress_total = total
                    self.lbl_progress.configure(text=f"{processed} / {total}")
                    self.progress.set(min(max(processed / total, 0), 1) if total else 0)
                    self.lbl_status.configure(text=f"Buscando... {len(self._search_results)} arquivo(s) encontrado(s)")
                elif kind == "error":
                    self._stop_progress_animation()
                    self.lbl_status.configure(text="Falha na busca.")
                    self.btn_search.configure(state="normal")
                    self.btn_stop.configure(state="disabled")
                    messagebox.showerror("Erro", payload[0], parent=self)
                elif kind == "done":
                    self._stop_progress_animation()
                    count, interrupted, denied = payload
                    self._perm_denied = denied
                    elapsed = time.time() - self._search_start
                    status = "interrompida" if interrupted else "concluída"
                    extra = f" | sem acesso: {denied}" if denied else ""
                    if not interrupted:
                        self.lbl_progress.configure(text=f"{self._progress_processed} / {self._progress_total}")
                        if self._progress_processed >= self._progress_total:
                            self.progress.set(1)
                        elif self._progress_total:
                            self.progress.set(min(max(self._progress_processed / self._progress_total, 0), 1))
                        else:
                            self.progress.set(0)
                    self.lbl_status.configure(text=f"Busca {status}: {count} arquivo(s) em {elapsed:.1f}s{extra}")
                    self.btn_search.configure(state="normal")
                    self.btn_stop.configure(state="disabled")
        except queue.Empty:
            pass
        self._polling = self.after(120, self._drain_queue)

    def _sort_column(self, col, reverse):
        data = [(self.tree.set(k, col), k) for k in self.tree.get_children("")]
        def key(v):
            try:
                if col == "size_num": return float(str(v[0]).replace(",", "."))
                if col == "days_accessed": return int(v[0])
            except Exception:
                pass
            return str(v[0]).lower()
        data.sort(key=key, reverse=reverse)
        for i, (_, k) in enumerate(data):
            self.tree.move(k, "", i)
        self.tree.heading(col, command=lambda: self._sort_column(col, not reverse))

    def _selected_items(self):
        return [self._row_data[i] for i in self.tree.selection() if i in self._row_data]

    def _on_menu(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            if row not in self.tree.selection():
                self.tree.selection_set(row)
            self._menu.tk_popup(event.x_root, event.y_root)

    def _on_double_click(self, _event):
        self._open_selected_file()

    def _open_selected_file(self):
        items = self._selected_items()
        if not items: return
        try:
            os.startfile(items[0]["full_path"])
        except Exception as e:
            messagebox.showerror("Erro", f"Não foi possível abrir:\n{e}", parent=self)

    def _open_selected_folder(self):
        items = self._selected_items()
        if not items: return
        try:
            os.startfile(items[0]["path"])
        except Exception as e:
            messagebox.showerror("Erro", f"Não foi possível abrir pasta:\n{e}", parent=self)

    def _copy_selected_path(self):
        items = self._selected_items()
        if not items: return
        text = "\n".join(i["full_path"] for i in items)
        self.clipboard_clear()
        self.clipboard_append(text)
        self.lbl_status.configure(text=f"{len(items)} caminho(s) copiado(s).")

    def _move_selected_to_recycle_bin(self):
        items = self._selected_items()
        if not items: return
        if not messagebox.askyesno("Lixeira", f"Mover {len(items)} item(ns) para a Lixeira?", parent=self):
            return
        ok, err = svc.mover_para_lixeira([i["full_path"] for i in items])
        if not ok:
            messagebox.showerror("Erro", err, parent=self)
            return
        selected = set(self.tree.selection())
        for iid in list(selected):
            if iid in self._row_data:
                self._search_results = [r for r in self._search_results if r is not self._row_data[iid]]
                del self._row_data[iid]
                self.tree.delete(iid)
        self.lbl_status.configure(text=f"{len(items)} item(ns) movido(s) para a Lixeira.")

    def _export_results(self):
        if not self._search_results:
            messagebox.showwarning("Aviso", "Não há resultados para exportar.", parent=self)
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv", filetypes=[("CSV", "*.csv"), ("Texto", "*.txt")], initialfile="busca_arquivos.csv")
        if not path: return
        try:
            import csv
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(["Nome", "Extensão", "Pasta", "Caminho", "Tamanho", "Unidade", "Criação", "Modificação", "Acesso", "Dias sem acesso"])
                for i in self._search_results:
                    w.writerow([i["name"], i["ext"], i["path"], i["full_path"], i["size_num"], i["size_unit"], i["created"], i["modified"], i["accessed"], i["days_accessed"]])
            messagebox.showinfo("Sucesso", f"Exportado:\n{path}", parent=self)
        except Exception as e:
            messagebox.showerror("Erro", f"Falha ao exportar:\n{e}", parent=self)

    def destroy(self):
        self._fechado = True
        self._stop_event.set()
        self._stop_progress_animation()
        if self._polling:
            try:
                self.after_cancel(self._polling)
            except Exception:
                pass
            self._polling = None
        super().destroy()


def main():
    app = BuscadorArquivosApp()
    app.mainloop()


if __name__ == "__main__":
    main()