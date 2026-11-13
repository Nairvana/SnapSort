import ctypes

try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SnapSort.Desktop.0.1")
except Exception:
    pass
