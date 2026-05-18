# llama_server_ui_desktop.py
import tkinter as tk
from tkinter import filedialog, scrolledtext, messagebox, ttk
import subprocess
import os
import threading
import json
import sys
import ctypes
import requests
import queue
import glob
import logging
from logging.handlers import RotatingFileHandler
import time

try:
    import pystray
except ImportError:
    pystray = None
try:
    from PIL import Image, ImageDraw
except ImportError:
    Image = None
    ImageDraw = None

# ========== 常量定义 ==========
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(BASE_DIR, "llama_server_config.json")
GEN_CONFIG_DIR = os.path.join(BASE_DIR, "config")
os.makedirs(GEN_CONFIG_DIR, exist_ok=True)
LOG_FILE = os.path.join(BASE_DIR, "llama_server_ui.log")

LIGHT_THEME = {
    "bg": "#F0F0F0",
    "fg": "#000000",
    "entry_bg": "#FFFFFF",
    "entry_fg": "#000000",
    "frame_bg": "#E8E8E8",
    "label_bg": "#F0F0F0",
    "text_bg": "#FFFFFF",
    "text_fg": "#000000",
    "highlight": "#0078D7",
}
DARK_THEME = {
    "bg": "#1E1E1E",
    "fg": "#E0E0E0",
    "entry_bg": "#252526",
    "entry_fg": "#E0E0E0",
    "frame_bg": "#2D2D2D",
    "label_bg": "#1E1E1E",
    "text_bg": "#1E1E1E",
    "text_fg": "#E0E0E0",
    "highlight": "#0078D4",
}

class LlamaServerUI:
    def __init__(self, root):
        self.current_theme = "light"
        self.theme_colors = LIGHT_THEME.copy()
        # 高DPI支持（仅Windows）
        if sys.platform == "win32":
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except AttributeError:
                ctypes.windll.user32.SetProcessDPIAware()
            try:
                monitor = ctypes.windll.user32.MonitorFromPoint(0, 0, 2)
                if monitor:
                    dpi_x = ctypes.c_uint()
                    dpi_y = ctypes.c_uint()
                    ctypes.windll.shcore.GetDpiForMonitor(monitor, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
                    scaling_factor = dpi_x.value / 96.0
                    root.tk.call('tk', 'scaling', scaling_factor)
            except:
                try:
                    dc = ctypes.windll.user32.GetDC(0)
                    logical_dpi = ctypes.windll.gdi32.GetDeviceCaps(dc, 88)
                    ctypes.windll.user32.ReleaseDC(0, dc)
                    scaling_factor = logical_dpi / 96.0
                    root.tk.call('tk', 'scaling', scaling_factor)
                except:
                    pass

        self.root = root
        self.root.geometry("950x920")
        self.root.resizable(True, True)
        self.root.option_add('*Font', 'TkDefaultFont 9')
        # 设置窗口标题
        self.root.title("llama-server")

        self.root.protocol("WM_DELETE_WINDOW", self.on_window_close)
        self.root.bind("<Unmap>", self.on_window_minimize)

        self.process = None
        self._start_lock = threading.Lock()
        self.config = self.load_config()

        # 日志记录到程序所在目录
        self.logger = logging.getLogger('LlamaServerUI')
        if not self.logger.handlers:
            self.logger.setLevel(logging.INFO)
            handler = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding='utf-8')
            formatter = logging.Formatter('%(asctime)s %(levelname)s: %(message)s')
            handler.setFormatter(formatter)
            self.logger.addHandler(handler)

        self.create_widgets()
        self.load_config_to_ui()
        self.load_gen_config_list()

        self._save_after_id = None
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)

        self.queue = queue.Queue()
        self.process_queued_calls()

        self.tray_icon = None
        self.tray_thread = None
        self.create_tray_icon()
        self.tray_running = False
        self.have_tray = self.tray_icon is not None

        if sys.platform == "win32":
            self.root.bind("<Map>", self.on_window_mapped)

    def on_window_mapped(self, event):
        try:
            dpi = ctypes.windll.user32.GetDpiForWindow(self.root.winfo_id())
            scaling_factor = dpi / 96.0
            self.root.tk.call('tk', 'scaling', scaling_factor)
        except:
            pass

    def create_widgets(self):
        # === 顶部工具栏（包含退出按钮） ===
        top_frame = tk.Frame(self.root)
        top_frame.pack(fill="x", padx=10, pady=(5,0))

        # 左侧显示程序名称（可选）
        tk.Label(top_frame, text="llama-server 启动器", font=("Arial", 10, "bold")).pack(side="left")

        spacer = tk.Frame(top_frame)
        spacer.pack(side="left", fill="x", expand=True)

        self.btn_theme = tk.Button(top_frame, text="🌙 夜间模式", command=self.toggle_theme, width=12)
        self.btn_theme.pack(side="right", padx=5)

        btn_quit = tk.Button(top_frame, text="退出", command=self.quit_app, bg="lightcoral", width=8)
        btn_quit.pack(side="right", padx=5)

        # === 服务器可执行文件选择 ===
        frame_server = tk.LabelFrame(self.root, text="llama-server 可执行文件", padx=5, pady=5)
        frame_server.pack(fill="x", padx=10, pady=5)

        self.server_path = tk.StringVar()
        tk.Entry(frame_server, textvariable=self.server_path, width=60).pack(side="left", padx=5)
        tk.Button(frame_server, text="浏览...", command=self.browse_server).pack(side="left")

        # === 模式选择 ===
        self.frame_mode = tk.LabelFrame(self.root, text="运行模式", padx=5, pady=5)
        self.frame_mode.pack(fill="x", padx=10, pady=5)

        self.mode = tk.StringVar(value="single")  # "single" 或 "router"
        tk.Radiobutton(self.frame_mode, text="传统模式（指定单个模型）", variable=self.mode, value="single", command=self.toggle_mode).pack(side="left", padx=10)
        tk.Radiobutton(self.frame_mode, text="路由模式（动态切换模型）", variable=self.mode, value="router", command=self.toggle_mode).pack(side="left", padx=10)

        # === 传统模式：模型文件选择 ===
        self.frame_single = tk.LabelFrame(self.root, text="模型文件（传统模式）", padx=5, pady=5)
        self.frame_single.pack(fill="x", padx=10, pady=5)

        # 第一行：模型文件选择
        row_model = tk.Frame(self.frame_single)
        row_model.pack(fill="x", pady=2)
        self.model_path = tk.StringVar()
        tk.Entry(row_model, textvariable=self.model_path, width=60).pack(side="left", padx=5)
        tk.Button(row_model, text="浏览...", command=self.browse_model).pack(side="left")

        # 第二行：多模态文件选择 + 启用多模态按钮
        row_mmproj = tk.Frame(self.frame_single)
        row_mmproj.pack(fill="x", pady=2)
        self.mmproj_path = tk.StringVar()
        self.mmproj_entry = tk.Entry(row_mmproj, textvariable=self.mmproj_path, width=60, state="disabled")
        self.mmproj_entry.pack(side="left", padx=5)
        self.mmproj_button = tk.Button(row_mmproj, text="浏览...", command=self.browse_mmproj, state="disabled")
        self.mmproj_button.pack(side="left")
        self.mmproj_enabled = tk.BooleanVar(value=False)
        tk.Checkbutton(row_mmproj, text="启用多模态支持 (--mmproj)", variable=self.mmproj_enabled, command=self.toggle_mmproj).pack(side="left", padx=10)

        # === 路由模式：模型文件夹和额外参数 ===
        self.frame_router = tk.LabelFrame(self.root, text="模型文件夹（路由模式）", padx=5, pady=5)
        # 注意：frame_router的pack将在toggle_mode中处理

        # 文件夹选择
        row_folder = tk.Frame(self.frame_router)
        row_folder.pack(fill="x", pady=2)
        self.model_folder = tk.StringVar()
        tk.Entry(row_folder, textvariable=self.model_folder, width=60).pack(side="left", padx=5)
        tk.Button(row_folder, text="浏览文件夹...", command=self.browse_folder).pack(side="left")

        # 最大驻留模型数
        row_max = tk.Frame(self.frame_router)
        row_max.pack(fill="x", pady=2)
        tk.Label(row_max, text="最大驻留模型数 (--models-max):", width=25, anchor="w").pack(side="left")
        self.models_max = tk.IntVar(value=4)
        tk.Spinbox(row_max, from_=1, to=16, textvariable=self.models_max, width=10).pack(side="left", padx=5)

        # 自动加载提示（可选）
        self.no_autoload = tk.BooleanVar(value=False)
        tk.Checkbutton(self.frame_router, text="启动时不自动加载任何模型 (--no-models-autoload)", variable=self.no_autoload).pack(anchor="w", padx=20, pady=2)

        # === 公共参数区域 ===
        frame_params = tk.LabelFrame(self.root, text="运行参数（适用于所有模式）", padx=5, pady=5)
        frame_params.pack(fill="x", padx=10, pady=5)

        row1 = tk.Frame(frame_params)
        row1.pack(fill="x", pady=2)
        tk.Label(row1, text="GPU层数 (-ngl):", width=15, anchor="w").pack(side="left")
        self.ngl = tk.IntVar(value=99)
        tk.Spinbox(row1, from_=0, to=200, textvariable=self.ngl, width=10).pack(side="left", padx=5)

        tk.Label(row1, text="线程数 (-t):", width=10, anchor="w").pack(side="left", padx=(20,0))
        self.threads = tk.IntVar(value=4)
        tk.Spinbox(row1, from_=1, to=64, textvariable=self.threads, width=10).pack(side="left", padx=5)

        tk.Label(row1, text="单槽位 (-np):", width=10, anchor="w").pack(side="left", padx=(20,0))
        self.np = tk.IntVar(value=1)
        tk.Spinbox(row1, from_=1, to=10, textvariable=self.np, width=10).pack(side="left", padx=5)

        row2 = tk.Frame(frame_params)
        row2.pack(fill="x", pady=2)
        tk.Label(row2, text="批大小 (-b):", width=15, anchor="w").pack(side="left")
        self.batch = tk.IntVar(value=2048)
        tk.Spinbox(row2, from_=1, to=8192, textvariable=self.batch, width=10).pack(side="left", padx=5)

        tk.Label(row2, text="物理批大小 (-ub):", width=12, anchor="w").pack(side="left", padx=(20,0))
        self.ubatch = tk.IntVar(value=512)
        tk.Spinbox(row2, from_=1, to=2048, textvariable=self.ubatch, width=10).pack(side="left", padx=5)

        tk.Label(row2, text="提示缓存 (--cache-ram):", width=15, anchor="w").pack(side="left", padx=(20,0))
        self.cache_ram = tk.IntVar(value=0)
        tk.Spinbox(row2, from_=0, to=1000, textvariable=self.cache_ram, width=10).pack(side="left", padx=5)

        row3 = tk.Frame(frame_params)
        row3.pack(fill="x", pady=2)
        tk.Label(row3, text="主机 (--host):", width=10, anchor="w").pack(side="left")
        self.host = tk.StringVar(value="0.0.0.0")
        tk.Entry(row3, textvariable=self.host, width=15).pack(side="left", padx=5)

        tk.Label(row3, text="端口 (--port):", width=8, anchor="w").pack(side="left", padx=(10,0))
        self.port = tk.IntVar(value=8080)
        tk.Spinbox(row3, from_=1, to=65535, textvariable=self.port, width=8).pack(side="left", padx=5)

        # === 开关选项 ===
        frame_switches = tk.LabelFrame(self.root, text="开关选项", padx=5, pady=5)
        frame_switches.pack(fill="x", padx=10, pady=5)

        # 第一行开关
        row_switches1 = tk.Frame(frame_switches)
        row_switches1.pack(fill="x", pady=2)
        self.no_mmap = tk.BooleanVar(value=True)
        tk.Checkbutton(row_switches1, text="--no-mmap", variable=self.no_mmap).pack(side="left", padx=10)
        self.mlock = tk.BooleanVar(value=True)
        tk.Checkbutton(row_switches1, text="--mlock", variable=self.mlock).pack(side="left", padx=10)

        # 第二行：Flash Attention 模式选择
        tk.Label(row_switches1, text="Flash Attention:", width=20, anchor="w").pack(side="left", padx=5)
        self.flash_attn_mode = tk.StringVar(value="auto")
        self.flash_attn_combo = ttk.Combobox(row_switches1, textvariable=self.flash_attn_mode,
                                              values=["auto", "on", "off"], state="readonly", width=8)
        self.flash_attn_combo.pack(side="left", padx=5)

        frame_gen_params = tk.LabelFrame(self.root, text="大模型生成参数（自定义配置）", padx=5, pady=5)
        frame_gen_params.pack(fill="x", padx=10, pady=5)

        # 配置选择行
        row_config = tk.Frame(frame_gen_params)
        row_config.pack(fill="x", pady=2)
        tk.Label(row_config, text="配置选择:", width=15, anchor="w").pack(side="left")
        self.gen_config_name = tk.StringVar()
        self.gen_config_combo = ttk.Combobox(row_config, textvariable=self.gen_config_name, state="readonly", width=20)
        self.gen_config_combo.pack(side="left", padx=5)
        self.gen_config_combo.bind("<<ComboboxSelected>>", self.on_gen_config_selected)

        # 配置操作按钮
        tk.Button(row_config, text="保存配置", command=self.save_gen_config, width=10).pack(side="left", padx=5)
        tk.Button(row_config, text="保存当前配置", command=self.save_current_config, width=12).pack(side="left", padx=5)
        tk.Button(row_config, text="删除配置", command=self.delete_gen_config, width=10).pack(side="left", padx=5)
        tk.Label(row_config, text="配置名:", width=8, anchor="w").pack(side="left", padx=(10,0))
        self.new_config_name = tk.StringVar(value="默认配置")
        tk.Entry(row_config, textvariable=self.new_config_name, width=15).pack(side="left", padx=5)

        # 生成参数行1
        row_gen1 = tk.Frame(frame_gen_params)
        row_gen1.pack(fill="x", pady=1)
        tk.Label(row_gen1, text="temperature:", width=12, anchor="w").pack(side="left")
        self.temperature = tk.DoubleVar(value=1.0)
        tk.Spinbox(row_gen1, from_=0.0, to=2.0, increment=0.05, textvariable=self.temperature, width=8, format="%.2f").pack(side="left", padx=3)

        tk.Label(row_gen1, text="top_p:", width=6, anchor="w").pack(side="left", padx=(10,0))
        self.top_p = tk.DoubleVar(value=0.95)
        tk.Spinbox(row_gen1, from_=0.0, to=1.0, increment=0.05, textvariable=self.top_p, width=8, format="%.2f").pack(side="left", padx=3)

        tk.Label(row_gen1, text="top_k:", width=6, anchor="w").pack(side="left", padx=(10,0))
        self.top_k = tk.IntVar(value=20)
        tk.Spinbox(row_gen1, from_=0, to=100, textvariable=self.top_k, width=8).pack(side="left", padx=3)

        # 生成参数行2
        row_gen2 = tk.Frame(frame_gen_params)
        row_gen2.pack(fill="x", pady=1)
        tk.Label(row_gen2, text="min_p:", width=12, anchor="w").pack(side="left")
        self.min_p = tk.DoubleVar(value=0.0)
        tk.Spinbox(row_gen2, from_=0.0, to=1.0, increment=0.05, textvariable=self.min_p, width=8, format="%.2f").pack(side="left", padx=3)

        tk.Label(row_gen2, text="presence_penalty:", width=14, anchor="w").pack(side="left", padx=(5,0))
        self.presence_penalty = tk.DoubleVar(value=1.5)
        tk.Spinbox(row_gen2, from_=0.0, to=5.0, increment=0.1, textvariable=self.presence_penalty, width=8, format="%.2f").pack(side="left", padx=3)

        tk.Label(row_gen2, text="repetition_penalty:", width=14, anchor="w").pack(side="left", padx=(5,0))
        self.repetition_penalty = tk.DoubleVar(value=1.0)
        tk.Spinbox(row_gen2, from_=0.0, to=5.0, increment=0.1, textvariable=self.repetition_penalty, width=8, format="%.2f").pack(side="left", padx=3)

        # 生成参数行3：上下文大小、n_predict、cache_type
        row_gen3 = tk.Frame(frame_gen_params)
        row_gen3.pack(fill="x", pady=1)
        tk.Label(row_gen3, text="上下文大小 (--ctx-size):", width=20, anchor="w").pack(side="left")
        self.context = tk.IntVar(value=8192)
        tk.Spinbox(row_gen3, from_=128, to=32768, increment=512, textvariable=self.context, width=8).pack(side="left", padx=3)

        tk.Label(row_gen3, text="n_predict:", width=10, anchor="w").pack(side="left", padx=(10,0))
        self.n_predict = tk.IntVar(value=2048)
        tk.Spinbox(row_gen3, from_=128, to=8192, increment=128, textvariable=self.n_predict, width=8).pack(side="left", padx=3)

        tk.Label(row_gen3, text="cache_type_k:", width=12, anchor="w").pack(side="left", padx=(10,0))
        self.cache_type_k = tk.StringVar(value="f16")
        cache_k_combo = ttk.Combobox(row_gen3, textvariable=self.cache_type_k, values=["f32", "f16", "bf16", "q8_0", "q4_0", "q4_1", "q5_0", "q5_1"], state="readonly", width=8)
        cache_k_combo.pack(side="left", padx=3)

        tk.Label(row_gen3, text="cache_type_v:", width=12, anchor="w").pack(side="left", padx=(10,0))
        self.cache_type_v = tk.StringVar(value="f16")
        cache_v_combo = ttk.Combobox(row_gen3, textvariable=self.cache_type_v, values=["f32", "f16", "bf16", "q8_0", "q4_0", "q4_1", "q5_0", "q5_1"], state="readonly", width=8)
        cache_v_combo.pack(side="left", padx=3)

        # 生成参数行4：chat-template-kwargs和jinja模板（放到最底下）
        row_gen4 = tk.Frame(frame_gen_params)
        row_gen4.pack(fill="x", pady=2)
        tk.Label(row_gen4, text="chat-template-kwargs:", width=15, anchor="w").pack(side="left")
        self.chat_template_kwargs = tk.StringVar(value='{"enable_thinking": false}')
        chat_entry = tk.Entry(row_gen4, textvariable=self.chat_template_kwargs, width=60)
        chat_entry.pack(side="left", padx=5, fill="x", expand=True)

        # jinja参数勾选项
        self.jinja = tk.BooleanVar(value=False)
        tk.Checkbutton(row_gen4, text="启用jinja模板", variable=self.jinja).pack(side="left", padx=10)

        # 生成参数行5：自定义启动参数
        row_gen5 = tk.Frame(frame_gen_params)
        row_gen5.pack(fill="x", pady=2)
        tk.Label(row_gen5, text="自定义参数:", width=15, anchor="w").pack(side="left")
        self.custom_args = tk.StringVar(value='')
        custom_entry = tk.Entry(row_gen5, textvariable=self.custom_args, width=70)
        custom_entry.pack(side="left", padx=5, fill="x", expand=True)
        tk.Label(row_gen5, text="如: --verbose", anchor="w", fg="gray").pack(side="left", padx=5)

        # === 控制按钮（新增热更新按钮） ===
        frame_buttons = tk.Frame(self.root)
        frame_buttons.pack(fill="x", padx=10, pady=5)

        # 保存按钮引用以便主题切换时保持状态颜色
        self.btn_start = tk.Button(frame_buttons, text="启动服务器", command=self.start_server, width=15)
        self.btn_stop = tk.Button(frame_buttons, text="停止服务器", command=self.stop_server, width=15)
        self.btn_update = tk.Button(frame_buttons, text="更新推理参数", command=self.update_inference_params, width=15)
        self.btn_start.pack(side="left", padx=5)
        self.btn_stop.pack(side="left", padx=5)
        self.btn_update.pack(side="left", padx=5)
        tk.Button(frame_buttons, text="复制启动命令", command=self.copy_command).pack(side="left", padx=5)
        tk.Button(frame_buttons, text="保存配置", command=self.save_config).pack(side="left", padx=5)

        # === 输出日志区域 ===
        frame_log = tk.LabelFrame(self.root, text="运行日志", padx=5, pady=5)
        frame_log.pack(fill="both", expand=True, padx=10, pady=5)

        self.log_area = scrolledtext.ScrolledText(frame_log, wrap="word", height=15)
        self.log_area.pack(fill="both", expand=True)

        # 初始化模式显示
        self.toggle_mode()
        self.apply_theme()
        # 初始化按钮状态（服务器未运行）
        self.set_button_states(is_running=False)

    def toggle_theme(self):
        if self.current_theme == "light":
            self.current_theme = "dark"
            self.theme_colors = DARK_THEME.copy()
            self.btn_theme.config(text="☀️ 日间模式")
        else:
            self.current_theme = "light"
            self.theme_colors = LIGHT_THEME.copy()
            self.btn_theme.config(text="🌙 夜间模式")
        self.apply_theme()

    def apply_theme(self):
        colors = self.theme_colors
        self.root.configure(bg=colors["bg"])
        for widget in self.root.winfo_children():
            self._apply_theme_to_widget(widget, colors)

    def _apply_theme_to_widget(self, widget, colors):
        try:
            widget_class = widget.winfo_class()
            if widget_class in ("Frame", "Labelframe"):
                widget.configure(bg=colors["frame_bg"])
                try:
                    widget.configure(fg=colors["fg"])
                except:
                    pass
                for child in widget.winfo_children():
                    self._apply_theme_to_widget(child, colors)
            elif widget_class == "Label":
                widget.configure(bg=colors["label_bg"], fg=colors["fg"])
            elif widget_class == "Entry":
                widget.configure(bg=colors["entry_bg"], fg=colors["entry_fg"])
            elif widget_class == "Text":
                widget.configure(bg=colors["text_bg"], fg=colors["text_fg"])
            elif widget_class == "Button":
                # 跳过特殊状态按钮（启动/停止/更新），它们有自己的状态颜色
                if widget not in [getattr(self, 'btn_start', None), getattr(self, 'btn_stop', None), getattr(self, 'btn_update', None)]:
                    widget.configure(bg=colors["entry_bg"], fg=colors["fg"], activebackground=colors["frame_bg"], activeforeground=colors["fg"])
            elif widget_class == "Checkbutton":
                widget.configure(bg=colors["bg"], fg=colors["fg"], selectcolor=colors["entry_bg"], activebackground=colors["bg"], activeforeground=colors["fg"])
            elif widget_class == "Radiobutton":
                if self.current_theme == "dark":
                    # 夜间模式下设置选中颜色为高亮色
                    widget.configure(bg=colors["bg"], fg=colors["fg"], selectcolor=colors["highlight"], activebackground=colors["bg"], activeforeground=colors["fg"])
                else:
                    # 日间模式重置selectcolor为默认值（空字符串表示使用系统默认）
                    widget.configure(bg=colors["bg"], fg=colors["fg"], selectcolor="", activebackground=colors["bg"], activeforeground=colors["fg"])
            elif widget_class == "Spinbox":
                widget.configure(bg=colors["entry_bg"], fg=colors["entry_fg"])
            elif widget_class == "TCombobox":
                try:
                    widget.configure(fieldbackground=colors["entry_bg"], foreground=colors["fg"], background=colors["bg"])
                except:
                    pass
        except Exception:
            pass

    def toggle_mode(self):
        """根据所选模式显示/隐藏对应控件"""
        if self.mode.get() == "single":
            self.frame_single.pack(fill="x", padx=10, pady=5, after=self.frame_mode)
            self.frame_router.pack_forget()
        else:
            self.frame_router.pack(fill="x", padx=10, pady=5, after=self.frame_mode)
            self.frame_single.pack_forget()

    def toggle_mmproj(self):
        """切换多模态支持的状态"""
        if self.mmproj_enabled.get():
            self.mmproj_entry.config(state="normal")
            self.mmproj_button.config(state="normal")
        else:
            self.mmproj_entry.config(state="disabled")
            self.mmproj_button.config(state="disabled")

    def browse_server(self):
        filename = filedialog.askopenfilename(
            title="选择 llama-server 可执行文件",
            filetypes=[("所有文件", "*")]
        )
        if filename:
            basename = os.path.basename(filename)
            # 验证文件名是否以 llama-server 开头
            if not basename.startswith("llama-server"):
                response = messagebox.askyesno("确认", f"选中的文件 '{basename}' 不是以 llama-server 开头。\n确定要使用此文件吗？")
                if not response:
                    return
            self.server_path.set(filename)
            self.log(f"选择服务器可执行文件: {filename}\n")
            
            # 检查文件是否存在
            if not os.path.exists(filename):
                self.log("警告: 选中的文件不存在\n")

    def browse_folder(self):
        folder = filedialog.askdirectory(title="选择模型文件夹")
        if folder:
            self.model_folder.set(folder)
            self.log(f"选择模型文件夹: {folder}\n")
            
            # 检查文件夹中是否有 gguf 文件
            if os.path.isdir(folder):
                gguf_files = glob.glob(os.path.join(folder, "*.gguf"))
                if gguf_files:
                    self.log(f"找到 {len(gguf_files)} 个 gguf 文件\n")
                else:
                    self.log("警告: 文件夹中没有找到 .gguf 文件\n")

    def browse_model(self):
        filename = filedialog.askopenfilename(
            title="选择模型文件",
            filetypes=[("GGUF files", "*.gguf"), ("All files", "*.*")]
        )
        if filename:
            self.model_path.set(filename)
            self.log(f"选择模型文件: {filename}\n")
            
            # 检查文件是否存在且大小合理
            if os.path.exists(filename):
                try:
                    file_size = os.path.getsize(filename)
                    size_mb = file_size / (1024 * 1024)
                    if size_mb < 10:
                        self.log("警告: 文件大小过小，可能不是有效的模型文件\n")
                    else:
                        self.log(f"文件大小: {size_mb:.1f} MB\n")
                except Exception as e:
                    self.log(f"获取文件大小时出错: {e}\n")

    def browse_mmproj(self):
        filename = filedialog.askopenfilename(
            title="选择多模态投影文件",
            filetypes=[("MMProj files", "*.gguf"), ("All files", "*.*")]
        )
        if filename:
            self.mmproj_path.set(filename)
            self.log(f"选择多模态投影文件: {filename}\n")
            
            # 检查文件是否存在
            if os.path.exists(filename):
                try:
                    file_size = os.path.getsize(filename)
                    size_mb = file_size / (1024 * 1024)
                    self.log(f"文件大小: {size_mb:.1f} MB\n")
                except Exception as e:
                    self.log(f"获取文件大小时出错: {e}\n")

    def build_command(self):
        # 基本存在性检查
        server = self.server_path.get()
        if not server:
            raise ValueError("请先选择 llama-server.exe")
        if not os.path.exists(server):
            raise ValueError("llama-server 可执行文件不存在: %s" % server)

        cmd = [server]

        if self.mode.get() == "single":
            # 传统模式：必须指定模型文件
            model = self.model_path.get()
            if not model:
                raise ValueError("传统模式下请选择模型文件")
            if not os.path.exists(model):
                raise ValueError("模型文件不存在: %s" % model)
            cmd.extend(["-m", model])
            
            # 多模态支持
            if self.mmproj_enabled.get():
                mmproj = self.mmproj_path.get()
                if not mmproj:
                    raise ValueError("启用多模态支持后请选择mmproj文件")
                if not os.path.exists(mmproj):
                    raise ValueError("mmproj文件不存在: %s" % mmproj)
                cmd.extend(["--mmproj", mmproj])
        else:
            # 路由模式：必须指定模型文件夹
            folder = self.model_folder.get()
            if not folder:
                raise ValueError("路由模式下请选择模型文件夹")
            if not os.path.isdir(folder):
                raise ValueError("模型文件夹不存在: %s" % folder)
            cmd.extend(["--models-dir", folder])
            if int(self.models_max.get()) > 0:
                cmd.extend(["--models-max", str(self.models_max.get())])
            if self.no_autoload.get():
                cmd.append("--no-models-autoload")

        # 公共参数并做基本验证
        try:
            ngl = int(self.ngl.get())
            threads = int(self.threads.get())
            np = int(self.np.get())
            batch = int(self.batch.get())
            ub = int(self.ubatch.get())
            cache_ram = int(self.cache_ram.get())
            ctx = int(self.context.get())
            port = int(self.port.get())
        except Exception:
            raise ValueError("数值参数无效，请检查输入")

        host = self.host.get()
        if not host:
            raise ValueError("主机地址不能为空")
        if port < 1 or port > 65535:
            raise ValueError("端口必须在 1-65535 之间")

        cmd.extend(["-ngl", str(ngl)])
        cmd.extend(["-t", str(threads)])
        cmd.extend(["-np", str(np)])
        cmd.extend(["-b", str(batch)])
        cmd.extend(["-ub", str(ub)])
        if cache_ram > 0:
            cmd.extend(["--cache-ram", str(cache_ram)])
        cmd.extend(["--host", host])
        cmd.extend(["--port", str(port)])
        if self.no_mmap.get():
            cmd.append("--no-mmap")
        if self.mlock.get():
            cmd.append("--mlock")
        cmd.extend(["--flash-attn", self.flash_attn_mode.get()])

        # 添加自定义生成参数（启动时生效，只有非空时才添加）
        temp = self.temperature.get()
        if temp != 0:
            cmd.extend(["--temp", f"{temp:.2f}"])
        
        top_p = self.top_p.get()
        if top_p != 0:
            cmd.extend(["--top-p", f"{top_p:.2f}"])
        
        top_k = self.top_k.get()
        if top_k != 0:
            cmd.extend(["--top-k", str(top_k)])
        
        min_p = self.min_p.get()
        if min_p != 0:
            cmd.extend(["--min-p", f"{min_p:.2f}"])
        
        presence_penalty = self.presence_penalty.get()
        if presence_penalty != 0:
            cmd.extend(["--presence-penalty", f"{presence_penalty:.2f}"])
        
        repetition_penalty = self.repetition_penalty.get()
        if repetition_penalty != 0:
            cmd.extend(["--repeat-penalty", f"{repetition_penalty:.2f}"])
        
        context = self.context.get()
        if context != 0:
            cmd.extend(["--ctx-size", str(context)])
        
        # 添加chat-template-kwargs参数（如果有）
        chat_template_kwargs = self.chat_template_kwargs.get().strip()
        if chat_template_kwargs:
            cmd.extend(["--chat-template-kwargs", chat_template_kwargs])
        
        # 添加jinja参数（如果启用）
        if self.jinja.get():
            cmd.append("--jinja")
        
        # 添加n_predict参数
        n_predict = self.n_predict.get()
        if n_predict != 0:
            cmd.extend(["--n-predict", str(n_predict)])
        
        # 添加cache_type参数
        cache_type_k = self.cache_type_k.get()
        if cache_type_k:
            cmd.extend(["--cache-type-k", cache_type_k])
        
        cache_type_v = self.cache_type_v.get()
        if cache_type_v:
            cmd.extend(["--cache-type-v", cache_type_v])

        # 添加自定义启动参数
        custom_args = self.custom_args.get().strip()
        if custom_args:
            # 将自定义参数字符串按空格分割，支持带引号的参数
            import shlex
            try:
                custom_args_list = shlex.split(custom_args)
                cmd.extend(custom_args_list)
            except:
                # 如果shlex解析失败，简单按空格分割
                cmd.extend(custom_args.split())

        return cmd

    def start_server(self):
        # 使用锁防止重复启动
        if not self._start_lock.acquire(blocking=False):
            messagebox.showwarning("警告", "服务器启动中，请稍后再试")
            return
        
        try:
            try:
                cmd = self.build_command()
            except ValueError as e:
                messagebox.showerror("错误", str(e))
                return

            if self.process and self.process.poll() is None:
                messagebox.showwarning("警告", "服务器已经在运行中")
                return

            self.log("启动命令: " + " ".join(cmd) + "\n")
            try:
                self.process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    bufsize=1,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
                )
                # 保存最后运行的配置
                self.config["last_gen_config"] = self.gen_config_name.get()
                try:
                    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                        json.dump(self.config, f, ensure_ascii=False, indent=4)
                except Exception as e:
                    self.log(f"保存最后运行配置失败: {e}\n")
                if self.process.stdout:
                    threading.Thread(target=self.read_output, daemon=True).start()
                else:
                    self.log("无法读取子进程输出 (stdout is None)\n")
                self.log("服务器已启动，等待日志...\n")
                # 等待服务器启动完成（2秒）
                threading.Thread(target=self.wait_server_ready, daemon=True).start()
            except Exception as e:
                import traceback
                self.log(f"启动失败: {e}\n{traceback.format_exc()}\n")
            else:
                # 设置按钮状态颜色
                self.set_button_states(is_running=True)
        finally:
            # 释放锁
            self._start_lock.release()

    def set_button_states(self, is_running):
        """设置按钮状态颜色，适应主题变化"""
        colors = self.theme_colors
        
        if is_running:
            # 服务器运行中：启动按钮禁用（灰色），停止按钮红色，更新按钮可用（蓝色）
            self.btn_start.configure(bg=colors.get("entry_bg", "#444"), fg="#888", state="disabled")
            self.btn_stop.configure(bg="#e74c3c", fg="white", state="normal")
            self.btn_update.configure(bg="#3498db", fg="white", state="normal")
        else:
            # 服务器未运行：启动按钮绿色，停止按钮禁用（灰色），更新按钮禁用（灰色）
            self.btn_start.configure(bg="#27ae60", fg="white", state="normal")
            self.btn_stop.configure(bg=colors.get("entry_bg", "#444"), fg="#888", state="disabled")
            self.btn_update.configure(bg=colors.get("entry_bg", "#444"), fg="#888", state="disabled")

    def wait_server_ready(self):
        """等待服务器启动完成，用于后续API调用"""
        time.sleep(2)
        self.log("服务器就绪，可使用「更新推理参数」功能\n")

    def read_output(self):
        proc = None
        try:
            proc = self.process
            if not proc or not proc.stdout:
                return
            for line in proc.stdout:
                self.log(line)
            try:
                proc.wait()
            except Exception:
                pass
            ret = proc.returncode if proc else None
            self.log(f"\n进程已退出，返回码: {ret}\n")
        except Exception as e:
            import traceback
            self.log(f"读取输出时出错: {e}\n{traceback.format_exc()}\n")
        finally:
            # 如果当前记录的进程是我们读取的进程，则清理引用
            try:
                if getattr(self, "process", None) is proc:
                    self.process = None
            except Exception:
                self.process = None

    def stop_server(self):
        proc = self.process
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                self.log("发送终止信号，等待进程退出...\n")
                try:
                    proc.wait(timeout=5)
                    self.log("服务器已停止\n")
                except Exception:
                    proc.kill()
                    self.log("进程未响应，已强制终止\n")
            except Exception as e:
                import traceback
                self.log(f"停止服务器时出错: {e}\n{traceback.format_exc()}\n")
            finally:
                if getattr(self, "process", None) is proc:
                    self.process = None
                # 设置按钮状态颜色
                self.set_button_states(is_running=False)
        else:
            self.log("没有正在运行的服务器\n")

    def copy_command(self):
        try:
            cmd = self.build_command()
        except ValueError as e:
            messagebox.showerror("错误", str(e))
            return
        cmd_str = " ".join(f'"{part}"' if ' ' in part else part for part in cmd)
        self.root.clipboard_clear()
        self.root.clipboard_append(cmd_str)
        messagebox.showinfo("提示", "启动命令已复制到剪贴板")

    def log(self, message):
        # UI 日志
        try:
            self.log_area.insert(tk.END, message)
            self.log_area.see(tk.END)
        except Exception:
            pass
        
        # 文件日志
        try:
            self.logger.info(message.strip())
        except Exception:
            pass

    # ==================== 新增核心功能：热更新推理参数 ====================
    def update_inference_params(self):
        """热更新推理参数（无需重启服务器）"""
        # 检查服务器是否运行
        if not self.process or self.process.poll() is not None:
            messagebox.showerror("错误", "服务器未运行！请先启动服务器再更新参数")
            return

        # 构建参数数据
        params = {
            "temperature": round(self.temperature.get(), 2),
            "top_p": round(self.top_p.get(), 2),
            "top_k": self.top_k.get(),
            "min_p": round(self.min_p.get(), 2),
            "presence_penalty": round(self.presence_penalty.get(), 2),
            "repeat_penalty": round(self.repetition_penalty.get(), 2),
            "ctx_size": self.context.get(),
            "n_predict": self.n_predict.get()
        }

        # 构建API地址
        api_host = self.host.get() if self.host.get() != "0.0.0.0" else "127.0.0.1"
        api_url = f"http://{api_host}:{self.port.get()}/v1/params"

        # 异步调用API更新参数（避免UI卡死）
        def ui_showinfo(title, msg):
            self.root.after(0, lambda: messagebox.showinfo(title, msg))

        def ui_showerror(title, msg):
            self.root.after(0, lambda: messagebox.showerror(title, msg))

        def ui_ask_restart():
            answer = messagebox.askyesno(
                "提示",
                "该版本的llama-server不支持热更新参数。\n\n是否重启服务器以应用新的推理参数？"
            )
            if answer:
                self.stop_server()
                self.root.after(100, self.start_server)

        def async_update():
            try:
                # 调用llama-server的参数更新API
                response = requests.post(
                    api_url,
                    json=params,
                    timeout=30
                )
                if response.status_code == 200:
                    self.log(f"成功更新推理参数: {params}\n")
                    ui_showinfo("成功", "推理参数已更新（无需重启服务器）！")
                else:
                    # 尝试使用/v1/chat/completions端点测试参数
                    test_url = f"http://{api_host}:{self.port.get()}/v1/chat/completions"
                    test_data = {
                        "model": self.model_path.get().split('/')[-1],
                        "messages": [{"role": "user", "content": "test"}],
                        "max_tokens": 10,
                        "temperature": params["temperature"],
                        "top_p": params["top_p"],
                        "top_k": params["top_k"],
                        "ctx_size": params["ctx_size"],
                        "n_predict": params["n_predict"]
                    }
                    test_response = requests.post(test_url, json=test_data, timeout=30)
                    if test_response.status_code == 200:
                        self.log(f"参数已设置并验证成功: {params}\n")
                        ui_showinfo("成功", "推理参数已验证（将在后续请求中生效）！")
                    else:
                        self.log(f"更新参数失败: HTTP {response.status_code} - {response.text}\n")
                        self.root.after(0, ui_ask_restart)
            except requests.exceptions.ConnectionError:
                self.log("更新参数失败: 无法连接到服务器API\n")
                ui_showerror("错误", "无法连接到服务器API，请检查服务器是否正常运行")
            except requests.exceptions.Timeout:
                self.log("更新参数失败: 服务器响应超时\n")
                ui_showerror("错误", "服务器响应超时，请检查服务器是否正常运行或尝试稍后再试")
            except Exception as e:
                self.log(f"更新参数异常: {e}\n")
                ui_showerror("错误", f"更新参数时发生异常：{str(e)}")

        # 启动异步线程
        threading.Thread(target=async_update, daemon=True).start()

    # ==================== 自定义生成参数配置管理 ====================
    def load_gen_config_list(self):
        """加载所有自定义生成参数配置到下拉列表"""
        try:
            # 保存当前选中的配置名
            current_config = self.gen_config_name.get()
            # 获取config文件夹下的所有json配置文件
            config_files = [f for f in os.listdir(GEN_CONFIG_DIR) if f.endswith(".json")]
            config_names = [os.path.splitext(f)[0] for f in config_files]
            # 填充下拉列表
            self.gen_config_combo['values'] = config_names
            # 如果有配置
            if config_names:
                # 如果当前选中的配置存在，则继续选中它并加载参数
                if current_config in config_names:
                    self.gen_config_combo.set(current_config)
                    self.on_gen_config_selected(None)
                else:
                    # 否则选中第一个并加载参数
                    self.gen_config_combo.current(0)
                    self.on_gen_config_selected(None)
        except Exception as e:
            self.log(f"加载配置列表失败: {e}\n")
            messagebox.showerror("错误", f"加载配置列表失败: {e}")

    def on_gen_config_selected(self, event):
        """选择配置后加载参数"""
        config_name = self.gen_config_name.get()
        if not config_name:
            return
        config_path = os.path.join(GEN_CONFIG_DIR, f"{config_name}.json")
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                config = json.load(f)
            # 加载参数到UI
            self.temperature.set(config.get("temperature", 1.0))
            self.top_p.set(config.get("top_p", 0.95))
            self.top_k.set(config.get("top_k", 20))
            self.min_p.set(config.get("min_p", 0.0))
            self.presence_penalty.set(config.get("presence_penalty", 1.5))
            # 支持两种键名：repeat_penalty 和 repetition_penalty
            repeat_penalty = config.get("repeat_penalty", config.get("repetition_penalty", 1.0))
            self.repetition_penalty.set(repeat_penalty)
            # 支持两种键名：n_ctx 和 context
            n_ctx = config.get("n_ctx", config.get("context", 8192))
            self.context.set(n_ctx)
            self.chat_template_kwargs.set(config.get("chat_template_kwargs", '{"enable_thinking": false}'))
            self.jinja.set(config.get("jinja", False))  # 加载jinja参数
            self.n_predict.set(config.get("n_predict", 2048))
            # 处理缓存类型，支持旧的fp16/fp32和新的f16/f32
            cache_type_k = config.get("cache_type_k", "f16")
            cache_type_k = cache_type_k.replace("fp16", "f16").replace("fp32", "f32")
            self.cache_type_k.set(cache_type_k)
            
            cache_type_v = config.get("cache_type_v", "f16")
            cache_type_v = cache_type_v.replace("fp16", "f16").replace("fp32", "f32")
            self.cache_type_v.set(cache_type_v)
            # 加载自定义启动参数
            self.custom_args.set(config.get("custom_args", ""))
            # 只有在服务器运行时才显示配置加载信息
            if self.process and self.process.poll() is None:
                self.log(f"已加载配置: {config_name}\n")
        except Exception as e:
            self.log(f"加载配置 {config_name} 失败: {e}\n")
            messagebox.showerror("错误", f"加载配置 {config_name} 失败: {e}")

    def save_gen_config(self):
        """保存当前生成参数为自定义配置"""
        config_name = self.new_config_name.get().strip()
        if not config_name:
            messagebox.showerror("错误", "配置名不能为空！")
            return
        
        # 验证chat-template-kwargs的JSON格式
        chat_template_kwargs = self.chat_template_kwargs.get().strip()
        if chat_template_kwargs:
            try:
                json.loads(chat_template_kwargs)
            except json.JSONDecodeError as e:
                messagebox.showerror("错误", f"chat-template-kwargs不是有效的JSON格式：{e}")
                return
        
        # 组装配置数据
        config_data = {
            "temperature": self.temperature.get(),
            "top_p": self.top_p.get(),
            "top_k": self.top_k.get(),
            "min_p": self.min_p.get(),
            "presence_penalty": self.presence_penalty.get(),
            "repeat_penalty": self.repetition_penalty.get(),
            "n_ctx": self.context.get(),
            "chat_template_kwargs": self.chat_template_kwargs.get(),
            "jinja": self.jinja.get(),  # jinja参数
            "n_predict": self.n_predict.get(),
            "cache_type_k": self.cache_type_k.get(),
            "cache_type_v": self.cache_type_v.get(),
            "custom_args": self.custom_args.get()
        }
        # 保存到文件
        config_path = os.path.join(GEN_CONFIG_DIR, f"{config_name}.json")
        try:
            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(config_data, f, ensure_ascii=False, indent=4)
            self.log(f"已保存配置: {config_name}\n")
            messagebox.showinfo("成功", f"配置 {config_name} 保存成功！")
            # 重新加载配置列表
            self.load_gen_config_list()
            # 选中刚保存的配置
            self.gen_config_combo.set(config_name)
            # 加载配置参数到UI
            self.on_gen_config_selected(None)
        except Exception as e:
            self.log(f"保存配置 {config_name} 失败: {e}\n")
            messagebox.showerror("错误", f"保存配置 {config_name} 失败: {e}")

    def save_current_config(self):
        """将当前修改的参数保存到当前选中的配置文件中"""
        config_name = self.gen_config_name.get()
        if not config_name:
            messagebox.showerror("错误", "请先选择要保存的配置！")
            return
        
        # 验证chat-template-kwargs的JSON格式
        chat_template_kwargs = self.chat_template_kwargs.get().strip()
        if chat_template_kwargs:
            try:
                json.loads(chat_template_kwargs)
            except json.JSONDecodeError as e:
                messagebox.showerror("错误", f"chat-template-kwargs不是有效的JSON格式：{e}")
                return
        
        # 组装配置数据
        config_data = {
            "temperature": self.temperature.get(),
            "top_p": self.top_p.get(),
            "top_k": self.top_k.get(),
            "min_p": self.min_p.get(),
            "presence_penalty": self.presence_penalty.get(),
            "repeat_penalty": self.repetition_penalty.get(),
            "n_ctx": self.context.get(),
            "chat_template_kwargs": self.chat_template_kwargs.get(),
            "jinja": self.jinja.get(),  # jinja参数
            "n_predict": self.n_predict.get(),
            "cache_type_k": self.cache_type_k.get(),
            "cache_type_v": self.cache_type_v.get(),
            "custom_args": self.custom_args.get()
        }
        # 保存到当前配置文件
        config_path = os.path.join(GEN_CONFIG_DIR, f"{config_name}.json")
        try:
            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(config_data, f, ensure_ascii=False, indent=4)
            self.log(f"已更新配置: {config_name}\n")
            messagebox.showinfo("成功", f"配置 {config_name} 已更新！")
        except Exception as e:
            self.log(f"更新配置 {config_name} 失败: {e}\n")
            messagebox.showerror("错误", f"更新配置 {config_name} 失败: {e}")

    def delete_gen_config(self):
        """删除选中的配置"""
        config_name = self.gen_config_name.get()
        if not config_name:
            messagebox.showerror("错误", "请先选择要删除的配置！")
            return
        if not messagebox.askyesno("确认", f"确定要删除配置 {config_name} 吗？"):
            return
        config_path = os.path.join(GEN_CONFIG_DIR, f"{config_name}.json")
        try:
            os.remove(config_path)
            self.log(f"已删除配置: {config_name}\n")
            messagebox.showinfo("成功", f"配置 {config_name} 删除成功！")
            # 重新加载配置列表
            self.load_gen_config_list()
        except Exception as e:
            self.log(f"删除配置 {config_name} 失败: {e}\n")
            messagebox.showerror("错误", f"删除配置 {config_name} 失败: {e}")

    # ==================== 原有配置持久化逻辑 ====================
    def load_config(self):
        """加载主配置文件"""
        default_config = {
            "server_path": "",
            "mode": "single",
            "model_path": "",
            "mmproj_enabled": False,
            "mmproj_path": "",
            "model_folder": "",
            "models_max": 4,
            "no_autoload": False,
            "ngl": 99,
            "threads": 4,
            "np": 1,
            "batch": 2048,
            "ubatch": 512,
            "cache_ram": 0,
            "host": "0.0.0.0",
            "port": 8080,
            "no_mmap": True,
            "mlock": True,
            "flash_attn_mode": "auto",
            "last_gen_config": "",
            "theme": "light"
        }
        try:
            if os.path.exists(CONFIG_FILE):
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    default_config.update(loaded)
        except Exception as e:
            self.log(f"加载配置失败，使用默认配置: {e}\n")
        return default_config

    def load_config_to_ui(self):
        """将配置加载到UI"""
        self.server_path.set(self.config.get("server_path", ""))
        self.mode.set(self.config.get("mode", "single"))
        self.model_path.set(self.config.get("model_path", ""))
        self.model_folder.set(self.config.get("model_folder", ""))
        self.models_max.set(self.config.get("models_max", 4))
        self.no_autoload.set(self.config.get("no_autoload", False))
        self.ngl.set(self.config.get("ngl", 99))
        self.threads.set(self.config.get("threads", 4))
        self.np.set(self.config.get("np", 1))
        self.batch.set(self.config.get("batch", 2048))
        self.ubatch.set(self.config.get("ubatch", 512))
        self.cache_ram.set(self.config.get("cache_ram", 0))
        self.host.set(self.config.get("host", "0.0.0.0"))
        self.port.set(self.config.get("port", 8080))
        self.no_mmap.set(self.config.get("no_mmap", True))
        self.mlock.set(self.config.get("mlock", True))
        self.flash_attn_mode.set(self.config.get("flash_attn_mode", "auto"))
        self.mmproj_enabled.set(self.config.get("mmproj_enabled", False))
        self.mmproj_path.set(self.config.get("mmproj_path", ""))
        self.toggle_mmproj()
        self.gen_config_name.set(self.config.get("last_gen_config", ""))
        saved_theme = self.config.get("theme", "light")
        if saved_theme == "dark":
            self.current_theme = "dark"
            self.theme_colors = DARK_THEME.copy()
            self.apply_theme()
            self.btn_theme.config(text="☀️ 日间模式")

    def save_config(self):
        """保存主配置文件"""
        self.config.update({
            "server_path": self.server_path.get(),
            "mode": self.mode.get(),
            "model_path": self.model_path.get(),
            "mmproj_enabled": self.mmproj_enabled.get(),
            "mmproj_path": self.mmproj_path.get(),
            "model_folder": self.model_folder.get(),
            "models_max": self.models_max.get(),
            "no_autoload": self.no_autoload.get(),
            "ngl": self.ngl.get(),
            "threads": self.threads.get(),
            "np": self.np.get(),
            "batch": self.batch.get(),
            "ubatch": self.ubatch.get(),
            "cache_ram": self.cache_ram.get(),
            "host": self.host.get(),
            "port": self.port.get(),
            "no_mmap": self.no_mmap.get(),
            "mlock": self.mlock.get(),
            "flash_attn_mode": self.flash_attn_mode.get(),
            "theme": self.current_theme
        })
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.config, f, ensure_ascii=False, indent=4)
            self.log("配置已保存\n")
            messagebox.showinfo("成功", "配置保存成功！")
        except Exception as e:
            self.log(f"保存配置失败: {e}\n")
            messagebox.showerror("错误", f"保存配置失败: {e}")

    def setup_autosave_traces(self):
        """设置参数变更自动保存（防抖）"""
        def on_var_change(*args):
            if self._save_after_id:
                self.root.after_cancel(self._save_after_id)
            self._save_after_id = self.root.after(1000, self.save_config)

        # 为所有关键变量添加追踪
        vars_to_trace = [
            self.server_path, self.mode, self.model_path, self.model_folder,
            self.models_max, self.no_autoload, self.ngl, self.threads,
            self.np, self.batch, self.ubatch, self.cache_ram, self.context, self.host, self.port,
            self.no_mmap, self.mlock, self.flash_attn_mode
        ]
        for var in vars_to_trace:
            var.trace_add("write", on_var_change)

    # ==================== 托盘和窗口管理 ====================
    def create_tray_icon(self):
        """创建系统托盘图标"""
        if not pystray or not Image or not ImageDraw:
            self.log("缺少pystray/PIL，禁用托盘功能\n")
            return
        try:
            # 创建托盘图标（根据当前主题显示太阳或月亮）
            image = self.create_tray_icon_image()
            # 获取当前主题状态文本
            theme_text = '☀️ 切换到日间模式' if self.current_theme == "dark" else '🌙 切换到夜间模式'
            # 定义托盘菜单
            menu = pystray.Menu(
                pystray.MenuItem('显示界面', self.on_tray_show),
                pystray.MenuItem('最小化窗口', self.on_tray_hide),
                pystray.MenuItem(theme_text, self.on_tray_toggle_theme),
                pystray.MenuItem('退出', self.on_tray_quit)
            )
            # 创建托盘图标
            self.tray_icon = pystray.Icon("llama-server", image, "llama-server", menu)
            
            # 启动托盘线程
            self.tray_thread = threading.Thread(target=self.tray_icon.run, daemon=True)
            self.tray_thread.start()
            self.tray_running = True
        except Exception as e:
            self.log(f"创建托盘失败: {e}\n")

    def create_tray_icon_image(self):
        """创建托盘图标（使用官方 llama PNG 图标）"""
        png_path = os.path.join(os.path.dirname(__file__), 'llama-icon.png')
        if os.path.exists(png_path):
            try:
                image = Image.open(png_path)
                # 调整大小到 64x64
                image = image.resize((64, 64), Image.Resampling.LANCZOS)
                return image
            except Exception as e:
                self.log(f"加载 PNG 图标失败: {e}\n")
        
        # 如果 PNG 加载失败，使用默认绘制的 llama 头像
        image = Image.new('RGB', (64, 64), color=(0, 0, 0))
        draw = ImageDraw.Draw(image)
        
        # 绘制 llama 头部轮廓
        draw.ellipse((10, 10, 54, 54), fill=(200, 200, 200))
        
        # 绘制耳朵
        draw.ellipse((12, 12, 22, 28), fill=(200, 200, 200))
        draw.ellipse((42, 12, 52, 28), fill=(200, 200, 200))
        
        # 绘制脸部白色区域
        draw.ellipse((18, 20, 46, 50), fill=(255, 255, 255))
        
        # 绘制眼睛
        draw.ellipse((22, 28, 28, 34), fill=(0, 0, 0))
        draw.ellipse((36, 28, 42, 34), fill=(0, 0, 0))
        
        # 绘制鼻子
        draw.ellipse((30, 38, 34, 42), fill=(0, 0, 0))
        
        # 绘制嘴巴
        draw.arc((26, 44, 38, 50), 0.2, 3.14-0.2, fill=(150, 100, 100), width=2)
        
        return image

    def update_tray_icon(self):
        """更新托盘图标"""
        if self.tray_icon:
            self.tray_icon.icon = self.create_tray_icon_image()

    def on_tray_show(self, icon, item):
        """托盘菜单 - 显示界面"""
        self.show_window()

    def on_tray_hide(self, icon, item):
        """托盘菜单 - 最小化窗口"""
        self.hide_window()

    def on_tray_toggle_theme(self, icon, item):
        """托盘菜单 - 切换主题"""
        self.toggle_theme()
        # 更新菜单文本
        theme_text = '☀️ 切换到日间模式' if self.current_theme == "dark" else '🌙 切换到夜间模式'
        # 重新创建托盘菜单
        menu = pystray.Menu(
            pystray.MenuItem('显示界面', self.on_tray_show),
            pystray.MenuItem('最小化窗口', self.on_tray_hide),
            pystray.MenuItem(theme_text, self.on_tray_toggle_theme),
            pystray.MenuItem('退出', self.on_tray_quit)
        )
        if self.tray_icon:
            self.tray_icon.menu = menu

    def on_tray_quit(self, icon, item):
        """托盘菜单 - 退出程序"""
        self.quit_app()

    def hide_window(self):
        """隐藏窗口到托盘"""
        if self.have_tray:
            self.root.withdraw()
            # 显示托盘提示
            if self.tray_icon:
                self.tray_icon.notify("Program minimized to tray", "llama-server")
        else:
            # 无托盘时最小化到任务栏
            self.root.iconify()

    def on_window_close(self):
        """窗口关闭事件处理"""
        if self.have_tray:
            # 有托盘时，最小化到托盘而不是关闭
            self.hide_window()
        else:
            # 无托盘时，直接退出
            self.quit_app()
    
    def on_window_minimize(self, event):
        """窗口最小化事件处理"""
        # 检查是否是最小化操作
        if self.root.state() == "iconic" and self.have_tray:
            # 延迟执行，避免与系统最小化冲突
            self.root.after(100, self.hide_window)

    def show_window(self):
        """显示窗口"""
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.root.state("normal")  # 确保窗口正常显示

    def show_server_status(self):
        """显示服务器状态"""
        if self.process and self.process.poll() is None:
            status = "运行中"
        else:
            status = "已停止"
        messagebox.showinfo("服务器状态", f"当前状态: {status}")

    def quit_app(self):
        """退出程序"""
        # 停止服务器
        self.stop_server()
        # 关闭托盘
        if self.tray_icon:
            self.tray_icon.stop()
        # 销毁窗口
        self.root.destroy()
        sys.exit(0)

    def process_queued_calls(self):
        """处理队列中的UI调用"""
        try:
            while True:
                func = self.queue.get_nowait()
                func()
        except queue.Empty:
            pass
        self.root.after(100, self.process_queued_calls)

if __name__ == "__main__":
    import sys, os, traceback
    try:
        # 单实例保护（仅 Windows）
        if sys.platform == "win32":
            try:
                import ctypes
                mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "LlamaServerUI_SingleInstance")
                if ctypes.windll.kernel32.GetLastError() == 183:
                    from tkinter import messagebox
                    messagebox.showwarning("警告", "程序已在运行中！")
                    sys.exit(0)
            except Exception:
                pass

        root = tk.Tk(className="llama-server")
        app = LlamaServerUI(root)
        root.mainloop()
    except Exception as e:
        # 捕获所有未处理异常，写入 crash.log
        crash_log = os.path.join(os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(__file__), "crash.log")
        with open(crash_log, "w", encoding="utf-8") as f:
            f.write(traceback.format_exc())
        # 尝试显示错误对话框（可能失败，但至少写了日志）
        try:
            from tkinter import messagebox
            messagebox.showerror("致命错误", f"程序启动失败，详情已写入:\n{crash_log}")
        except:
            pass
        sys.exit(1)
