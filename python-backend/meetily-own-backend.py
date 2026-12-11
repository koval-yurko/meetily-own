# PyInstaller entry script (a package module cannot be the entry: relative imports need the package).
from meetily_backend.server import main

main()
