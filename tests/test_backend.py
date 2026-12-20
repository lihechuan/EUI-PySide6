import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtWebEngineQuick import QtWebEngineQuick

from eui import initialize
from eui.component.ECaptchaRenderer import CaptchaRenderer
from eui.component.EEChartsBridge import EChartsBridge
from eui.component.EFileUploader import FileUploader
from eui.config.EDefaultConfig import DefaultConfig
from eui.style.palettes.EPaletteManager import PaletteManager
from eui.utils.ECodeTools import CodeTools
from eui.utils.ETextDocument import TextDocument
from eui_gallery.src.Example3DRuntime import GalleryRuntime
from eui_gallery.src.ExampleUpdater import GalleryUpdater
from eui_gallery.src.bootstrap import install_gallery


QtWebEngineQuick.initialize()


class BackendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_captcha_font_rounds_half_pixels_up(self):
        captcha = CaptchaRenderer()
        captcha.setHeight(48)
        for width, pixels in ((149, 22), (150, 23), (151, 23), (160, 24)):
            with self.subTest(width=width):
                captcha.setWidth(width)
                image = QImage(width, 48, QImage.Format_ARGB32)
                with QPainter(image) as painter:
                    captcha.paint(painter)
                    self.assertEqual(painter.font().pixelSize(), pixels)

    def test_chart_implicit_size(self):
        engine = QQmlEngine()
        initialize(engine)
        component = QQmlComponent(engine)
        component.setData(b"import EUI 1.0\nEChart {}", QUrl())
        chart = component.create()
        self.assertIsNotNone(chart, component.errorString())
        self.assertEqual((chart.implicitWidth(), chart.implicitHeight()), (480, 260))

    def test_table_rejects_unpaired_surrogates_before_python_conversion(self):
        engine = QQmlEngine()
        services = initialize(engine)
        component = QQmlComponent(engine)
        component.setData(
            b"""import EUI 1.0
ETable {
    function save(url, code) {
        const value = code ? String.fromCharCode(code) : String.fromCodePoint(0x1f600)
        return exportData(url, {type: "xlsx", data: [{name: value}]})
    }

    columns: [{prop: "name"}]
}""",
            QUrl(),
        )
        table = component.create()
        self.assertIsNotNone(table, component.errorString())
        with tempfile.TemporaryDirectory() as directory:
            url = QUrl.fromLocalFile(str(Path(directory) / "rows.xlsx"))
            self.assertTrue(table.save(url, 0))
            for code in (0xD800, 0xDC00):
                self.assertFalse(table.save(url, code))
                self.assertEqual(services["ETableIO"].readWorkbook(url)["matrix"], [["name"], ["😀"]])

    def test_table_pads_only_omitted_trailing_workbook_cells(self):
        from PySide6.QtTest import QSignalSpy

        engine = QQmlEngine()
        services = initialize(engine)
        component = QQmlComponent(engine)
        component.setData(
            b"""import EUI 1.0
ETable {
    signal imported(bool ok)

    function load(url) {
        importData(url, {type: "xlsx"}).then(function(ok) { imported(ok) })
    }

    columns: [{prop: "name"}, {prop: "score"}]
}""",
            QUrl(),
        )
        table = component.create()
        self.assertIsNotNone(table, component.errorString())
        with tempfile.TemporaryDirectory() as directory:
            url = QUrl.fromLocalFile(str(Path(directory) / "rows.xlsx"))
            results = QSignalSpy(table.imported)
            for index, row in enumerate((["Alice"], [], ["Bob", 10, 11])):
                self.assertTrue(services["ETableIO"].writeWorkbook(url, [["name", "score"], row])["ok"])
                table.load(url)
                self.assertTrue(results.count() > index or results.wait(3000))
                self.assertEqual(results.at(index), [index == 0])
                self.assertEqual(table.property("model").toVariant(), [{"name": "Alice", "score": ""}])

    def test_echarts_clear_before_ready_and_after_error_sends_empty_option(self):
        engine = QQmlEngine()
        initialize(engine)
        component = QQmlComponent(engine)
        component.setData(b"import EUI 1.0\nEECharts { visible: false }", QUrl())
        chart = component.create()
        self.assertIsNotNone(chart, component.errorString())
        bridge = chart.findChild(EChartsBridge)
        packets = []
        bridge.renderRequested.connect(lambda packet: packets.append(json.loads(packet)))
        chart.setOption({"series": [{"type": "pie"}]}, {})
        chart.clear()
        self.app.processEvents()
        self.assertFalse(packets)
        bridge.attach()
        for stage in ("startup", "invalid option"):
            with self.subTest(stage=stage):
                if stage == "invalid option":
                    bridge.report("ready", "{}")
                    bridge.report("error", stage)
                packets.clear()
                chart.clear()
                self.app.processEvents()
                self.assertEqual(len(packets), 1)
                self.assertTrue(packets[0]["applyOption"])
                self.assertEqual(packets[0]["option"], {})

    def test_echarts_clear_sends_one_empty_render_with_pending_settings(self):
        bridge = EChartsBridge()
        packets, commands = [], []
        bridge.renderRequested.connect(lambda packet: packets.append(json.loads(packet)))
        bridge.commandRequested.connect(lambda name, data: commands.append(name))
        bridge.attach()
        self.app.processEvents()
        packets.clear()
        bridge.report("ready", "{}")
        bridge.renderer = "svg"
        bridge.clear()
        self.assertEqual([packet["renderer"] for packet in packets], ["svg"])
        self.assertTrue(packets[0]["applyOption"])
        self.assertEqual(packets[0]["option"], {})
        self.app.processEvents()
        self.assertFalse(commands)
        self.assertEqual(len(packets), 1)

    def test_echarts_ready_changes_only_on_transitions(self):
        bridge = EChartsBridge()
        states, errors = [], []
        bridge.readyChanged.connect(lambda: states.append(bridge.ready))
        bridge.failed.connect(errors.append)
        for event in ("error", "ready", "ready", "error", "error", "ready"):
            bridge.report(event, "invalid option" if event == "error" else "{}")
        self.assertEqual(states, [True, False, True])
        self.assertEqual(errors, ["invalid option"] * 3)

    def test_echarts_option_set_during_render_is_applied(self):
        bridge = EChartsBridge()
        packets = []
        option = {"series": [{"type": "pie", "data": [1]}]}

        def on_render(packet):
            packets.append(json.loads(packet))
            if len(packets) == 1:
                bridge.setOption(option)

        bridge.renderRequested.connect(on_render)
        bridge.attach()
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual([packet["option"] for packet in packets], [{}, option])
        self.assertTrue(packets[-1]["applyOption"])

    def test_echarts_process_failure_honors_host_language(self):
        engine = QQmlEngine()
        services = initialize(engine)
        bridge = EChartsBridge()
        errors = []
        bridge.failed.connect(errors.append)
        for locale in ("zh", "en"):
            with self.subTest(locale=locale):
                bridge.language = locale
                bridge.terminate(49)
                expected = (
                    services["ELocale"].textsForLanguage(locale)["ChartProcessFailed"].replace("%1", "49")
                )
                self.assertEqual(errors[-1], expected)

    def test_advanced_rectangle_initial_theme(self):
        engine = QQmlEngine()
        services = initialize(engine)
        component = QQmlComponent(engine)
        component.setData(b"import EUI 1.0\nEAdvancedRectangle {}", QUrl())
        light = component.create()
        self.assertIsNotNone(light, component.errorString())
        services["ETheme"].setDark(True)
        dark = component.create()
        self.assertEqual(light.color, QColor("#ffffff"))
        self.assertEqual(dark.color, QColor("#141414"))
        component.setData(
            b'import QtQuick 2.15\nimport EUI 1.0\nEAdvancedRectangle { color: "#ffffff" }', QUrl()
        )
        custom = component.create()
        self.assertEqual(custom.color, QColor("#ffffff"))
        services["ETheme"].setDark(False)
        self.assertEqual(dark.color, QColor("#141414"))

    def test_palette_meta_types_are_shared(self):
        first, second = PaletteManager(), PaletteManager()
        for name in ("BasePalette", "StatePalette", "ThemePalette"):
            self.assertIs(type(getattr(first, name)), type(getattr(second, name)))

    def test_default_application_font(self):
        engine = QQmlEngine()
        services = initialize(engine)
        font = self.app.font()
        self.assertEqual(font.pixelSize(), 13)
        self.assertEqual(font.family(), services["EDefaultConfig"].primaryFontFamily)
        install_gallery(engine, services)
        self.assertEqual(self.app.font().pixelSize(), 14)

    def test_constant_font_properties_do_not_repeat_system_font_queries(self):
        from PySide6.QtGui import QFontDatabase

        with patch.object(QFontDatabase, "families", wraps=QFontDatabase.families) as families:
            config = DefaultConfig()
            expected = (config.primaryFontFamily, config.secondaryFontFamily)
            for _ in range(100):
                self.assertEqual((config.primaryFontFamily, config.secondaryFontFamily), expected)
            self.assertEqual(families.call_count, 1)

    def test_platform_font_selection(self):
        from PySide6.QtGui import QFontDatabase

        primary = QFontDatabase.systemFont(QFontDatabase.GeneralFont).family()
        fixed = QFontDatabase.systemFont(QFontDatabase.FixedFont).family()
        installed = ["Microsoft YaHei UI", "Segoe UI", "Consolas", "Menlo"]
        for platform, expected in (
            ("linux", (primary, fixed)),
            ("darwin", (primary, "Menlo")),
            ("win32", ("Microsoft YaHei UI", "Consolas")),
        ):
            with (
                self.subTest(platform=platform),
                patch("sys.platform", platform),
                patch.object(QFontDatabase, "families", return_value=installed),
            ):
                config = DefaultConfig()
                self.assertEqual((config.primaryFontFamily, config.secondaryFontFamily), expected)

    def test_services_keep_python_state_after_garbage_collection(self):
        engine = QQmlEngine()
        services = initialize(engine)
        gallery = install_gallery(engine, services)
        engine.collectGarbage()
        services["ETheme"].changeTheme()
        self.assertTrue(services["ETheme"].dark)
        self.assertTrue(gallery["exampleCatalog"].find("unknown").isNull())
        self.assertEqual(len(gallery["exampleData"].icons), 1044)

    def test_uploader_reports_readable_local_files(self):
        uploader = FileUploader()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hello.txt"
            path.write_text("hello", encoding="utf-8")
            info = uploader.fileInfo(QUrl.fromLocalFile(str(path)))
            self.assertTrue(info["readable"])
            self.assertEqual(info["size"], 5)
            self.assertEqual(info["mimeType"], "text/plain")
            nested = Path(directory) / "nested"
            nested.mkdir()
            (nested / "file #1.txt").write_bytes(b"hello")
            entries = uploader.directoryFiles(QUrl.fromLocalFile(directory))
            self.assertEqual(
                [entry["relativePath"] for entry in entries], ["hello.txt", "nested/file #1.txt"]
            )
            self.assertFalse(uploader.fileInfo(QUrl.fromLocalFile(directory))["readable"])
            self.assertFalse(uploader.fileInfo(QUrl("https://example.test/file"))["readable"])
            for suffix in ("?version=2", "#copy"):
                self.assertFalse(uploader.fileInfo(QUrl(path.as_uri() + suffix))["readable"])
                self.assertFalse(uploader.directoryFiles(QUrl(Path(directory).as_uri() + suffix)))

    def test_uploader_validates_fields_and_retries_with_json(self):
        from PySide6.QtNetwork import QHostAddress, QTcpServer
        from PySide6.QtTest import QSignalSpy

        server = QTcpServer()
        self.assertTrue(server.listen(QHostAddress.LocalHost))
        received = bytearray()

        def accept():
            socket = server.nextPendingConnection()

            def read():
                received.extend(bytes(socket.readAll()))
                headers, separator, body = received.partition(b"\r\n\r\n")
                if not separator:
                    return
                size = next(
                    int(line.split(b":")[1])
                    for line in headers.lower().splitlines()
                    if line.startswith(b"content-length:")
                )
                if len(body) >= size:
                    socket.write(b"HTTP/1.1 201 Created\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
                    socket.disconnectFromHost()

            socket.readyRead.connect(read)
            read()

        server.newConnection.connect(accept)
        uploader = FileUploader()
        uploader.language = "en"
        finished = QSignalSpy(uploader.finished)
        endpoint = QUrl(f"http://127.0.0.1:{server.serverPort()}/upload")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "file name.txt"
            path.write_bytes(b"payload")
            url = QUrl.fromLocalFile(str(path))
            cases = (
                {"headers": {"X-Mode": "a\nb"}},
                {"data": {"bad\0field": 1}},
                {"fieldName": 'bad"field'},
                {"data": {"config": [float("nan")]}},
            )
            for index, invalid in enumerate(cases):
                self.assertFalse(uploader.submit(url, endpoint, **invalid))
                self.assertFalse(uploader.busy)
                self.assertEqual(finished.count(), index + 1)
                self.assertTrue(finished.at(index)[4].startswith("Invalid"))
            self.assertTrue(
                uploader.submit(
                    url,
                    endpoint,
                    method="put",
                    data={"config": {"enabled": True}, "tags": [1, "ok"], "flag": False},
                )
            )
            self.assertTrue(finished.count() == 5 or finished.wait(5000))
            self.assertEqual(finished.at(4), [url, True, 201, "ok", ""])
            self.assertFalse(uploader.busy)
            self.assertTrue(received.startswith(b"PUT /upload HTTP/1.1"))
            for part in (
                b'filename="file name.txt"',
                b'{"enabled":true}',
                b'[1,"ok"]',
                b"\r\n\r\nfalse",
                b"payload",
            ):
                self.assertIn(part, received)

    def test_uploader_cancel_before_started_releases_file_and_reply(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtTest import QSignalSpy

        uploader = FileUploader()
        started = QSignalSpy(uploader.started)
        finished = QSignalSpy(uploader.finished)
        uploader.busyChanged.connect(uploader.cancel)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cancel.txt"
            path.write_bytes(b"payload")
            url = QUrl.fromLocalFile(str(path))
            self.assertTrue(uploader.submit(url, QUrl("http://127.0.0.1:1/")))
            self.assertTrue(finished.count() == 1 or finished.wait(3000))
            self.assertEqual(started.count(), 0)
            self.assertFalse(finished.at(0)[1])
            self.assertFalse(uploader.busy)
        del uploader
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_image_preview_downloads_inline_data(self):
        engine = QQmlEngine()
        initialize(engine)
        component = QQmlComponent(engine)
        cases = [
            ("EImage", "data:application/octet-stream,%00%FF+,%23#fragment", b"\x00\xff+,#"),
            ("EImage", "data:image/png;base64,", b""),
            ("EImage", "data:image/png;base64,YQ", b"a"),
            ("EImage", "data:image/png;base64,YWI", b"ab"),
            ("EImage", "data:image/png;BASE64,Y%09%0A%0C%0D%20Q==", b"a"),
            (
                "EImageViewer",
                "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP%2F%2F%2FywAAAAAAQABAAACAUwAOw%3D%3D",
                bytes.fromhex("47494638396101000100800000000000ffffff2c00000000010001000002014c003b"),
            ),
        ]
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "preview"
            url = QUrl.fromLocalFile(str(destination))
            for name, source, expected in cases:
                with self.subTest(component=name):
                    component.setData(f"import EUI 1.0\n{name} {{ visible: false }}".encode(), QUrl())
                    image = component.create()
                    self.assertIsNotNone(image, component.errorString())
                    image.setProperty("previewSrcList", [source])
                    saved = []
                    image.downloaded.connect(saved.append)
                    self.assertTrue(image.downloadPreview(url))
                    self.assertEqual(destination.read_bytes(), expected)
                    self.assertEqual(saved, [url])

    def test_image_preview_retries_from_http_error(self):
        from PySide6.QtNetwork import QHostAddress, QTcpServer
        from PySide6.QtTest import QSignalSpy

        server = QTcpServer()
        self.assertTrue(server.listen(QHostAddress.LocalHost))
        replies = [b"503 Unavailable", b"200 OK"]

        def accept():
            socket = server.nextPendingConnection()

            def respond():
                socket.readAll()
                socket.write(
                    b"HTTP/1.1 " + replies.pop(0) + b"\r\nContent-Length: 5\r\nConnection: close\r\n\r\nimage"
                )
                socket.disconnectFromHost()

            socket.readyRead.connect(respond)
            if socket.bytesAvailable():
                respond()

        server.newConnection.connect(accept)
        engine = QQmlEngine()
        initialize(engine)
        component = QQmlComponent(engine)
        component.setData(b"import EUI 1.0\nEImage { visible: false }", QUrl())
        image = component.create()
        self.assertIsNotNone(image, component.errorString())
        image.setProperty("previewSrcList", [f"http://127.0.0.1:{server.serverPort()}/image"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "saved #1.png"
            path.write_bytes(b"original")
            target = QUrl.fromLocalFile(str(path))
            states = []

            def retry(message):
                states.append(
                    (image.property("downloadBusy"), path.read_bytes(), image.downloadPreview(target))
                )

            image.downloadFailed.connect(retry)
            image.downloaded.connect(
                lambda url: states.append((image.property("downloadBusy"), path.read_bytes(), url))
            )
            failed = QSignalSpy(image.downloadFailed)
            saved = QSignalSpy(image.downloaded)
            self.assertTrue(image.downloadPreview(target))
            self.assertTrue(image.property("downloadBusy"))
            self.assertFalse(image.downloadPreview(target))
            self.assertTrue(failed.count() or failed.wait(5000))
            self.assertEqual(states[0], (False, b"original", True))
            self.assertTrue(saved.count() or saved.wait(5000))
            self.assertEqual(states[1:], [(False, b"image", target)])
            self.assertFalse(replies)

    def test_invalid_image_destination_preserves_existing_file(self):
        from eui.utils.EImageIO import ImageIO

        saver = ImageIO()
        errors = []
        saver.failed.connect(errors.append)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "existing.png"
            url = QUrl.fromLocalFile(str(path))
            for suffix in ("?version=2", "#copy"):
                with self.subTest(suffix=suffix):
                    path.write_bytes(b"original")
                    errors.clear()
                    target = QUrl(url.toString() + suffix)
                    self.assertFalse(saver.save(QUrl("data:,new"), target))
                    self.assertEqual(len(errors), 1)
                    self.assertEqual(path.read_bytes(), b"original")

    def test_invalid_inline_image_preserves_destination(self):
        from eui.utils.EImageIO import ImageIO

        saver = ImageIO()
        errors, saved = [], []
        saver.failed.connect(errors.append)
        saver.saved.connect(saved.append)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "existing.png"
            path.write_bytes(b"original")
            for source in (
                "data:image/png;base64",
                "data:image/png;base64,invalid!",
                "data:image/png;base64,Y",
                "data:image/png;base64,YQ=",
                "data:image/png;base64,YQ===",
                "data:image/png;base64,AA==AAAA",
                "data:image/png;base64,Y%0BQ==",
            ):
                with self.subTest(source=source):
                    errors.clear()
                    self.assertFalse(saver.save(QUrl(source), QUrl.fromLocalFile(str(path))))
                    self.assertEqual(len(errors), 1)
                    self.assertTrue(errors[0])
                    self.assertFalse(saved)
                    self.assertEqual(path.read_bytes(), b"original")

    def test_highlighting_preserves_unterminated_comments_and_operators(self):
        markup = CodeTools().highlight(
            'Text { text: "<unsafe>&"; value: 2/3 } /* open', {"string": QColor("red")}
        )
        self.assertIn("&lt;unsafe&gt;&amp;", markup)
        self.assertIn("/*&nbsp;open", markup)
        self.assertIn("2/3", markup)

    def test_highlighting_matches_qml_token_roles(self):
        colors = {"plain": "#101010", "property": "#222222", "member": "#333333", "number": "#444444",
                  "string": QColor("red"), "punctuation": "#555555"}
        result = CodeTools().highlight('标题 : root . Text\r\nx: -2.5e-6 + 0xAF\r"open<&', colors)
        self.assertTrue(result.startswith('<span style="color:#101010;">'))
        self.assertIn('<span style="color:#222222;">标题</span>', result)
        self.assertIn('<span style="color:#333333;">Text</span>', result)
        self.assertIn('<span style="color:#555555;">:</span>', result)
        for number in ("2.5e-6", "0xAF"):
            self.assertIn(f'<span style="color:#444444;">{number}</span>', result)
        self.assertIn('<span style="color:#ff0000;">&quot;open&lt;&amp;</span>', result)
        self.assertEqual(result.count("<br/>"), 2)
        self.assertEqual(CodeTools().highlight("a\t'b' / c", {"plain": "invalid"}), "a&nbsp;&nbsp;&nbsp;&nbsp;'b'&nbsp;/&nbsp;c")

    def test_runtime_reports_bundled_dependency(self):
        runtime = GalleryRuntime()
        self.assertTrue(runtime.installed)
        runtime.confirmReady()
        self.assertEqual(runtime.stage, "ready")

    def test_text_formatting_accepts_qml_color_values(self):
        engine = QQmlEngine()
        component = QQmlComponent(engine)
        component.setData(b'import QtQuick\nTextEdit { text: "hello" }', QUrl())
        root = component.create()
        self.assertIsNotNone(root, component.errorString())
        formatter = TextDocument()
        formatter.document = root.property("textDocument")
        self.assertTrue(formatter.apply(0, 5, "color", QColor("red")))
        self.assertEqual(formatter.formatAt(1)["color"], QColor("red"))
        self.assertFalse(formatter.apply(0, 5, "color", "invalid color"))

    def test_qml_can_bind_text_document_on_supported_qt_version(self):
        engine = QQmlEngine()
        initialize(engine)
        component = QQmlComponent(engine)
        component.setData(
            b"""import EUI.Private 1.0 as Private
import QtQuick
TextEdit {
    id: editor
    text: "hello"
    property QtObject formatter: Private.TextDocument { document: editor.textDocument }
}""",
            QUrl(),
        )
        root = component.create()
        self.assertIsNotNone(root, component.errorString())
        formatter = root.property("formatter")
        self.assertIsNotNone(formatter.document)
        self.assertTrue(formatter.apply(0, 5, "bold", True))
        self.assertTrue(formatter.formatAt(1)["bold"])


class UpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def release(self, url=None, size=4):
        base = "https://github.com/lihechuan/EUI-PySide6/releases/download/v9.0.0/"
        name = "eui_pyside6-9.0.0-py3-none-any.whl"
        return dict(
            tag_name="v9.0.0",
            assets=[
                dict(name=name, size=size, browser_download_url=url or base + name),
                dict(name="SHA256SUMS", size=100, browser_download_url=base + "SHA256SUMS"),
            ],
        )

    def test_new_release_requires_python_wheel_and_checksums(self):
        updater = GalleryUpdater()
        updater._release(json.dumps(self.release()).encode())
        self.assertEqual(updater.stage, "available")
        updater._release(json.dumps(self.release(url="https://untrusted.test/update.whl")).encode())
        self.assertEqual(updater.stage, "failed")
        self.assertEqual(updater.error, "missingPackage")

    def test_oversized_release_is_rejected(self):
        updater = GalleryUpdater()
        updater._release(json.dumps(self.release(size=128 * 1024 * 1024 + 1)).encode())
        self.assertEqual(updater.error, "missingPackage")

    def test_checksum_failure_cannot_install(self):
        updater = GalleryUpdater()
        updater._release(json.dumps(self.release()).encode())
        updater._development = False
        name = updater._asset["name"]
        checksum = hashlib.sha256(b"safe").hexdigest()
        responses = iter([(checksum + "  " + name).encode(), b"evil"])
        updater._request = lambda url, limit, callback: callback(next(responses))
        updater.install()
        self.assertEqual(updater.error, "hashMismatch")
        self.assertIsNone(updater._process)

    def test_source_checkout_cannot_replace_itself(self):
        updater = GalleryUpdater()
        updater._release(json.dumps(self.release()).encode())
        updater._development = True
        updater.install()
        self.assertEqual(updater.error, "developmentBuild")

    def test_frozen_windows_uses_platform_archive(self):
        updater = GalleryUpdater()
        updater._frozen = True
        release = self.release()
        name = "EUI-PySide6-Gallery-9.0.0-windows-x64-portable.zip"
        release["assets"][0].update(
            name=name,
            size=256 * 1024 * 1024,
            browser_download_url="https://github.com/lihechuan/EUI-PySide6/releases/download/v9.0.0/" + name,
        )
        with patch("sys.platform", "win32"), patch("platform.machine", return_value="AMD64"):
            updater._release(json.dumps(release).encode())
        self.assertEqual(updater.stage, "available")
        self.assertEqual(updater._asset["name"], name)

    def test_frozen_macos_selects_matching_architecture(self):
        for machine, architecture in (("x86_64", "x64"), ("arm64", "arm64")):
            updater = GalleryUpdater()
            updater._frozen = True
            release = self.release()
            name = f"EUI-PySide6-Gallery-9.0.0-macos-{architecture}-portable.zip"
            release["assets"][0].update(
                name=name,
                browser_download_url="https://github.com/lihechuan/EUI-PySide6/releases/download/v9.0.0/"
                + name,
            )
            with patch("sys.platform", "darwin"), patch("platform.machine", return_value=machine):
                updater._release(json.dumps(release).encode())
            self.assertEqual(updater.stage, "available")


if __name__ == "__main__":
    unittest.main()
