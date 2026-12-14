"""Checked PM0 adaptations for upstream scripts used on Cardputer Zero.

The recovery script resolves CPU and CUDA helpers while importing. PM0 defers
that choice, routes a battery graph to its viewer, and runs theremin on the
already-selected embedded client connection instead of opening a second pm3.
"""

from pathlib import Path
import hashlib


SCRIPT = Path("client/pyscripts/mfulc_counterfeit_recovery.py")
GRAPH_SCRIPT = Path("client/pyscripts/pm5_battery_test_graph.py")
THEREMIN_SCRIPT = Path("client/pyscripts/theremin.py")
PM3_HEADER = Path("client/include/pm3.h")
PM3_INTERFACE = Path("client/src/pm3.i")
# The v4.23346 Python API predates console_stream. Its theremin script must
# remain upstream rather than opening an invented embedded stream method.
STABLE_PM3_HEADER_SHA256 = "2d829b5501c0da780aade79e409afd96dc603d39f64f192c9b953d40ca7da7f6"
STABLE_PM3_INTERFACE_SHA256 = "b87ce915c8a3589809ad13e47011b6866436db83048a78ff2d9e703c731cf05b"
STABLE_THEREMIN_SHA256 = "04268ea46c62fecfd44fb45e691d134a228cf6272b623025a5c21343f8fba03c"
_EAGER = ('tools = {\n'
          '    "mfulc_des_brute": find_tool("mfulc_des_brute"),\n'
          '    "mfulc_des_brute_cuda": find_tool("mfulc_des_brute_cuda"),\n'
          '}\n')
_SELECT = 'brute_tool = tools["mfulc_des_brute_cuda"] if use_cuda else tools["mfulc_des_brute"]'
_LAZY = ('brute_tool = find_tool("mfulc_des_brute_cuda" if use_cuda else "mfulc_des_brute")'
         '  # PM0: select only the requested backend')
_GRAPH_SHOW = '    img = Image.open(output_path)\n    img.show()\n'
_GRAPH_PM0 = ('    from _pm0_graphics import show_saved_image\n'
              '    if not show_saved_image(output_path, "PM5 battery graph"):\n'
              '        img = Image.open(output_path)\n'
              '        img.show()\n')
_THEREMIN_RUN = '''def run_pm3_cmd(callback):
    # Start the process
    process = subprocess.Popen(
        [pm3_client, '-c', pm3_tune_cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,  # Line buffered
        shell=False
    )

    # Read the output line by line as it comes
    try:
        with process.stdout as pipe:
            for line in pipe:
                # Process each line
                l = line.strip()  # Strip to remove any extraneous newline characters
                callback(l)
    except Exception as e:
        print(f"An error occurred: {e}")
    finally:
        # Ensure the subprocess is properly terminated
        process.terminate()
        process.wait()
'''
_THEREMIN_PM0 = '''def run_pm3_cmd(callback):
    # PM0: use the current device owned by this embedded client session.
    import pm3

    device = pm3.pm3()

    def on_output(text):
        for line in text.replace("\\r", "\\n").splitlines():
            if line.strip():
                callback(line.strip())

    return device.console_stream(pm3_tune_cmd, on_output)
'''
_THEREMIN_EXIT = '''    def __exit__(self):
        self.stream.stop_stream()
        self.stream.close()
        self.p.terminate()
'''
_THEREMIN_EXIT_PM0 = '''    def __exit__(self):
        # PM0: SIGINT can close audio before the command returns to main().
        if getattr(self, "_pm0_closed", False):
            return
        self._pm0_closed = True
        try:
            self.stream.stop_stream()
        finally:
            try:
                self.stream.close()
            finally:
                self.p.terminate()
'''
_THEREMIN_MAIN = '''def main():
    f = foo()
    run_pm3_cmd(f.callback)
'''
_THEREMIN_MAIN_PM0 = '''def main():
    f = foo()
    try:
        run_pm3_cmd(f.callback)
    finally:
        f.__exit__()
'''


def apply(source_root: Path) -> Path:
    path = Path(source_root) / SCRIPT
    original = path.read_text(encoding="utf-8")
    graph_path = Path(source_root) / GRAPH_SCRIPT
    graph_original = graph_path.read_text(encoding="utf-8")
    theremin_path = Path(source_root) / THEREMIN_SCRIPT
    theremin_original = theremin_path.read_text(encoding="utf-8")
    header = Path(source_root) / PM3_HEADER
    if not header.is_file():
        raise RuntimeError("Upstream embedded Python API is missing; review PM0 adaptation")
    embedded_stream = "pm3_console_stream" in header.read_text(encoding="utf-8")
    if _EAGER not in original or _SELECT not in original:
        raise RuntimeError("Upstream ULC recovery tool lookup changed; review PM0 adaptation")
    if _GRAPH_SHOW not in graph_original:
        raise RuntimeError("Upstream PM5 battery graph display changed; review PM0 adaptation")
    if (theremin_original.count(_THEREMIN_RUN) != 1
            or theremin_original.count('import subprocess\n') != 1
            or theremin_original.count('pm3_client = "pm3"\n') != 1
            or theremin_original.count(_THEREMIN_EXIT) != 1
            or theremin_original.count(_THEREMIN_MAIN) != 1):
        raise RuntimeError("Upstream theremin client launch changed; review PM0 adaptation")
    if not embedded_stream:
        interface = Path(source_root) / PM3_INTERFACE
        def digest(path: Path) -> str:
            return hashlib.sha256(path.read_bytes()).hexdigest()
        if (not interface.is_file()
                or digest(header) != STABLE_PM3_HEADER_SHA256
                or digest(interface) != STABLE_PM3_INTERFACE_SHA256
                or digest(theremin_path) != STABLE_THEREMIN_SHA256):
            raise RuntimeError("Upstream embedded stream API changed; review PM0 adaptation")
    adapted = original.replace(_EAGER, "", 1).replace(_SELECT, _LAZY, 1)
    graph_adapted = graph_original.replace(_GRAPH_SHOW, _GRAPH_PM0, 1)
    if embedded_stream:
        theremin_adapted = (theremin_original.replace('import subprocess\n', '', 1)
                            .replace('pm3_client = "pm3"\n', '', 1)
                            .replace(_THEREMIN_RUN, _THEREMIN_PM0, 1)
                            .replace(_THEREMIN_EXIT, _THEREMIN_EXIT_PM0, 1)
                            .replace(_THEREMIN_MAIN, _THEREMIN_MAIN_PM0, 1))
    else:
        theremin_adapted = theremin_original
    path.write_text(adapted, encoding="utf-8")
    graph_path.write_text(graph_adapted, encoding="utf-8")
    theremin_path.write_text(theremin_adapted, encoding="utf-8")
    return path
