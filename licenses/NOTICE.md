# Components in the desktop distribution

The project’s Python sources are MIT-licensed. The application dynamically loads the unmodified Qt libraries supplied by the PySide6-Essentials wheels. The distribution uses Qt Core, Gui and Widgets, PySide6 and Shiboken 6 under LGPLv3. The libraries can be replaced or the application rebuilt from this repository. The LGPLv3 and GPLv3 texts are included beside this file. Qt and its plugins include additional third-party components with their own notices.

- [Qt 6.8.3 corresponding sources and third-party attribution files](https://download.qt.io/archive/qt/6.8/6.8.3/submodules/)
- [PySide and Shiboken 6.8.3 corresponding source](https://github.com/pyside/pyside-setup/tree/v6.8.3)
- [Qt third-party notices](https://doc.qt.io/qt-6.8/licenses-used-in-qt.html)
- [Qt for Python license information](https://doc.qt.io/qtforpython-6/licenses.html)

Each desktop build also includes its Python license and the PyInstaller bootloader license with the distribution exception. Gemini and Codex are products of their respective owners and are installed separately. This project is independent of Google and OpenAI.
