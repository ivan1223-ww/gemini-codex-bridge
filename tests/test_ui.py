import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from desktop import Window
from desktop_protocol import GEMINI_COLLABORATION
from desktop_service import DesktopService


class DesktopViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_first_connection_workspace_search_and_long_paths(self):
        groups = [{"id": key, "name": name, "roots": []} for key, name in
                  [("help", "帮助中心"), ("shop", "示例商店"), ("docs", "产品文档")]]
        titles = [("help", "审查搜索结果的排序"), ("help", "整理帮助中心的需求"),
                  ("shop", "商品列表的加载速度"), ("docs", "更新安装指南")]
        rows = [{"id": f"00000000-0000-4000-8000-{i:012d}", "title": title, "project_id": key,
                 "cwd": (r"C:\Projects\Help Center" if os.name == "nt" else "/Projects/Help Center"),
                 "model": "gpt-6.2-sol", "effort": "xhigh", "updated": 10-i}
                for i, (key, title) in enumerate(titles)]
        with tempfile.TemporaryDirectory() as tmp:
            service = DesktopService(tmp)
            with patch.object(service.native, "catalogue", return_value=(groups, rows)):
                window = Window(service)
                try:
                    window.show()
                    for _ in range(100):
                        self.app.processEvents()
                        window.tick()
                        if len(window.rows) == 4:
                            break
                        time.sleep(.01)
                    self.assertEqual(window.tree.topLevelItemCount(), 3)
                    self.assertEqual(window.settings_button.text(), "配置 Gemini")
                    service.last_mcp = time.time()
                    window.tick()
                    self.assertEqual(window.connection.text(), "已收到 MCP 调用")
                    self.assertTrue(window.thread.isHidden())
                    for _ in range(5):
                        self.app.processEvents()
                    if os.environ.get("GEMINI_CODEX_PREVIEW"):
                        self.assertTrue(window.grab().save(os.environ["GEMINI_CODEX_PREVIEW"]))
                    window.id_toggle.click()
                    self.assertFalse(window.thread.isHidden())
                    window.set_filter(True)
                    self.assertEqual(window.empty_action.text(), "查看全部聊天")
                    window.empty_action.click()
                    window.search.setText("无匹配")
                    self.assertEqual(window.empty_action.text(), "清除搜索")
                    window.empty_action.click()
                    self.assertEqual(window.selected, rows[0]["id"])
                    with patch.object(QApplication, "clipboard") as clipboard:
                        with patch.object(service.native, "issue", return_value="sample-code"):
                            window.issue(window.selected)
                            binding_text = clipboard.return_value.setText.call_args.args[0]
                            self.assertIn("验证口令 sample-code", binding_text)
                            self.assertIn(GEMINI_COLLABORATION, binding_text)

                        def copy_from_settings(dialog):
                            copy_button = next(control for control in dialog.findChildren(QPushButton)
                                               if control.text() == "复制协作指令")
                            copy_button.click()

                        with patch.object(service, "connector_command", return_value="mcp command"), \
                                patch.object(QDialog, "exec", new=copy_from_settings):
                            window.setup()
                        clipboard.return_value.setText.assert_called_with(GEMINI_COLLABORATION)
                    rows[0]["title"] = "完整聊天名称 " * 24
                    rows[0]["cwd"] += "/中文路径abcdefghijklmnopqrstuvwxyz" * 12
                    window.rebuild()
                    window.resize(650, 470)
                    for _ in range(8):
                        self.app.processEvents()
                    for field in (window.heading, window.cwd, window.thread):
                        self.assertLessEqual(field.document().size().height(), field.viewport().height()+1)
                    self.assertGreater(window.tree.visualItemRect(window.tree.currentItem()).height(), 40)
                finally:
                    window.close()

    def test_custom_codex_executable_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = DesktopService(Path(tmp))
            service.set_codex_path(sys.executable)
            saved = DesktopService(tmp)
            self.assertEqual(saved.native.codex, [str(Path(sys.executable).resolve())])
            saved.set_codex_path("")
            self.assertIsNone(DesktopService(tmp).native.codex)
