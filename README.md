from pathlib import PurePosixPath

# pathmagic

Install:
```bash
pip install "pathmagic @ git+https://github.com/Muranieum/pathmagic.git"
```

Usage:
```python
from pathmagic import smart_path

path = smart_path(r"C:\Users\your\file.npy")
p = smart_path(r"C:\Users\your\file.npy", "p") -> PurePosixPath
w = smart_path(r"C:\Users\your\file.npy", "w") -> PureWindowsPath
```


