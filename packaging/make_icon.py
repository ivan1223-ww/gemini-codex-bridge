"""Render the two-chat application mark as an OS-native, multi-resolution icon."""

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen


def png(size):
    bitmap = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    bitmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(bitmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 64, size / 64)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#225c47"))
    painter.drawRoundedRect(QRectF(3, 3, 58, 58), 14, 14)
    painter.setPen(QPen(QColor("#aed9bf"), 3))
    painter.drawRoundedRect(QRectF(14, 17, 27, 21), 5, 5)
    painter.setPen(QPen(QColor("#ffffff"), 3))
    painter.drawRoundedRect(QRectF(25, 28, 25, 19), 5, 5)
    painter.end()
    data = QByteArray()
    stream = QBuffer(data)
    stream.open(QIODevice.OpenModeFlag.WriteOnly)
    if not bitmap.save(stream, "PNG"):
        raise RuntimeError("Could not write the application icon")
    return bytes(data)


def make_icon(target):
    if target.suffix == ".icns":
        chunks = []
        for size, name in [(16, b"icp4"), (32, b"icp5"), (128, b"ic07"), (256, b"ic08"),
                           (512, b"ic09"), (1024, b"ic10")]:
            data = png(size)
            chunks.append(struct.pack(">4sI", name, len(data) + 8) + data)
        body = b"".join(chunks)
        target.write_bytes(struct.pack(">4sI", b"icns", 8 + len(body)) + body)
    else:
        images = [(size, png(size)) for size in (16, 24, 32, 48, 64, 128, 256)]
        offset = 6 + 16 * len(images)
        entries = []
        for size, data in images:
            entries.append(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset))
            offset += len(data)
        target.write_bytes(struct.pack("<HHH", 0, 1, len(images)) + b"".join(entries) +
                           b"".join(data for _, data in images))


if __name__ == "__main__":
    make_icon(Path(sys.argv[1]))
