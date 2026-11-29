"""Image and video preview widgets for local files."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, QTimer, Qt, QUrl
from PySide6.QtGui import QColor, QImageIOHandler, QImageReader, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton, QGridLayout, QLabel, QPlainTextEdit, QSizePolicy, QSlider, QStackedWidget, QStyle,
    QStyleOptionSlider, QVBoxLayout, QWidget,
)

FOLDER_ITEM_ROLE = Qt.ItemDataRole.UserRole + 1
PREVIEW_SIZE_STYLE = "color: #dedbe2; background: transparent; font-size: 11px;"
IMAGE_EXTENSIONS = (
    "jpg", "jpeg", "png", "webp", "gif", "avif", "heic", "heif", "bmp",
    "tif", "tiff",
)
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS + ("mp4", "m4v", "mov", "webm", "mkv", "avi", "mpeg", "mpg")
IMAGE_LOADER = ThreadPoolExecutor(max_workers=2, thread_name_prefix="image-preview")


def label(text, name):
    widget = QLabel(text)
    widget.setObjectName(name)
    return widget


def read_preview_image(path):
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    rotated = bool(reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90)
    if size.isValid() and max(size.width(), size.height()) > 4096:
        reader.setScaledSize(size.scaled(QSize(4096, 4096), Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if not size.isValid():
        size = image.size()
    elif rotated:
        size.transpose()
    return image, size


class ImagePreview(QLabel):
    def __init__(self):
        super().__init__()
        self.setObjectName("imagePreview")
        self.setAccessibleName("圖片預覽")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setMargin(10)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setMinimumSize(180, 75)
        self.image = QPixmap()
        self.dimensions = QLabel(self)
        self.dimensions.move(10, 10)
        self.dimensions.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.dimensions.setStyleSheet(PREVIEW_SIZE_STYLE)
        self.pending_image = None
        self.load_timer = QTimer(self, interval=16)
        self.load_timer.timeout.connect(self.finish_image_load)
        self.show_path(None)

    def show_path(self, path):
        if self.pending_image is not None:
            self.pending_image.cancel()
            self.pending_image = None
        self.load_timer.stop()
        self.image = QPixmap()
        self.dimensions.hide()
        self.setContentsMargins(0, 0, 0, 0)
        if not path:
            self.setText("選擇左側檔名以預覽圖片")
            return
        self.setText("")
        self.pending_image = IMAGE_LOADER.submit(read_preview_image, path)
        self.load_timer.start()

    def finish_image_load(self):
        if self.pending_image is None or not self.pending_image.done():
            return
        result, self.pending_image = self.pending_image, None
        self.load_timer.stop()
        try:
            image, size = result.result()
        except (OSError, RuntimeError):
            self.setText("此檔案沒有可顯示的圖片預覽")
            return
        self.image = QPixmap.fromImage(image)
        if self.image.isNull():
            self.setText("此檔案沒有可顯示的圖片預覽")
        else:
            self.dimensions.setText(f"{size.width()} × {size.height()}")
            self.dimensions.adjustSize()
            self.setContentsMargins(0, self.dimensions.geometry().bottom() + 1, 0, 0)
            self.dimensions.show()
            self.update_image()

    def update_image(self):
        if not self.image.isNull():
            area = self.contentsRect().size() - QSize(2 * self.margin(), 2 * self.margin())
            if area.width() > 0 and area.height() > 0:
                ratio = self.devicePixelRatioF()
                pixels = (area * ratio).boundedTo(self.image.size())
                preview = self.image.scaled(pixels, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation)
                preview.setDevicePixelRatio(ratio)
                self.setPixmap(preview)

    def event(self, event):
        handled = super().event(event)
        if (event.type() == QEvent.Type.DevicePixelRatioChange
                and hasattr(self, "image")):
            self.update_image()
        return handled

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_image()


class PlaybackButton(QAbstractButton):
    def __init__(self):
        super().__init__()
        self.setFixedSize(38, 32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.set_playing(False)

    def set_playing(self, playing):
        self.playing = playing
        text = "暫停" if playing else "播放"
        self.setAccessibleName(text)
        self.setToolTip(text)
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setOpacity(1.0 if self.isEnabled() else 0.45)
            if self.hasFocus():
                painter.setPen(QPen(QColor("#dfcaef"), 1, Qt.PenStyle.DotLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(QRectF(1, 1, 36, 30), 3, 3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#bca6cc" if self.isDown() else "#dfcaef"))
            if self.playing:
                painter.drawRoundedRect(QRectF(12, 8, 5, 16), 1.2, 1.2)
                painter.drawRoundedRect(QRectF(21, 8, 5, 16), 1.2, 1.2)
            else:
                icon = QPainterPath(QPointF(13, 9.5))
                icon.quadTo(13, 7, 15.2, 8.3)
                icon.lineTo(26, 14.7)
                icon.quadTo(28.2, 16, 26, 17.3)
                icon.lineTo(15.2, 23.7)
                icon.quadTo(13, 25, 13, 22.5)
                icon.closeSubpath()
                painter.drawPath(icon)


class ClickSlider(QSlider):
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            option = QStyleOptionSlider()
            self.initStyleOption(option)
            style = self.style()
            control = QStyle.ComplexControl.CC_Slider
            handle = style.subControlRect(control, option, QStyle.SubControl.SC_SliderHandle, self)
            point = event.position().toPoint()
            if not handle.contains(point):
                groove = style.subControlRect(control, option, QStyle.SubControl.SC_SliderGroove, self)
                span = max(0, groove.width() - handle.width())
                position = point.x() - groove.left() - handle.width() // 2
                value = QStyle.sliderValueFromPosition(
                    self.minimum(), self.maximum(), position, span, option.upsideDown)
                self.setValue(value)
                self.sliderMoved.emit(self.value())
        super().mousePressEvent(event)


class MediaPreview(QStackedWidget):
    def __init__(self):
        super().__init__()
        self.image_preview = ImagePreview()
        self.addWidget(self.image_preview)
        self.text_preview = QPlainTextEdit()
        self.text_preview.setReadOnly(True)
        self.addWidget(self.text_preview)
        self.setMinimumSize(self.image_preview.minimumSize())
        self.player = None

    def create_video_preview(self):
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget

        self.video_page = QWidget()
        layout = QVBoxLayout(self.video_page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.video_dimensions = QLabel()
        self.video_dimensions.setStyleSheet(PREVIEW_SIZE_STYLE)
        self.video_dimensions.setContentsMargins(10, 8, 0, 0)
        self.video_dimensions.hide()
        layout.addWidget(self.video_dimensions)
        self.video = QVideoWidget()
        layout.addWidget(self.video, 1)
        self.video_error = label("", "hint")
        self.video_error.setWordWrap(True)
        self.video_error.hide()
        layout.addWidget(self.video_error)
        self.seek = ClickSlider(Qt.Orientation.Horizontal)
        self.seek.setAccessibleName("影片播放進度")
        self.seek.setRange(0, 0)
        layout.addWidget(self.seek)
        self.play_button = PlaybackButton()
        self.play_button.clicked.connect(self.toggle_playback)
        self.volume = ClickSlider(Qt.Orientation.Horizontal)
        self.volume.setAccessibleName("音量")
        self.volume.setToolTip("音量")
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(64)
        controls = QGridLayout()
        controls.setHorizontalSpacing(0)
        controls.setColumnMinimumWidth(0, self.volume.width())
        controls.setColumnStretch(0, 1)
        controls.setColumnStretch(2, 1)
        controls.addWidget(self.play_button, 0, 1)
        controls.addWidget(self.volume, 0, 2, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(controls)

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.volume.setValue(round(self.audio.volume() * 100))
        self.volume.valueChanged.connect(lambda value: self.audio.setVolume(value / 100))
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.playbackStateChanged.connect(
            lambda state: self.play_button.set_playing(state == QMediaPlayer.PlaybackState.PlayingState))
        self.player.durationChanged.connect(lambda duration: self.seek.setRange(0, duration))
        self.player.positionChanged.connect(self.update_video_position)
        self.player.seekableChanged.connect(self.seek.setEnabled)
        self.player.metaDataChanged.connect(self.update_video_dimensions)
        self.player.activeTracksChanged.connect(self.update_video_dimensions)
        self.video.videoSink().videoSizeChanged.connect(self.update_video_dimensions)
        self.player.errorOccurred.connect(self.show_video_error)
        self.seek.setEnabled(False)
        self.seek.sliderMoved.connect(self.player.setPosition)
        self.addWidget(self.video_page)

    def show_item(self, item):
        path = (item.data(0, Qt.ItemDataRole.UserRole)
                if item is not None and not item.data(0, FOLDER_ITEM_ROLE) else None)
        self.show_path(path)

    def show_path(self, path):
        if self.player is not None:
            self.player.setSource(QUrl())
        extension = Path(path).suffix.lower().lstrip(".") if path else ""
        if extension == "txt":
            self.image_preview.show_path(None)
            limit = 128 * 1024
            try:
                with Path(path).open("rb") as stream:
                    data = stream.read(limit + 1)
                text = data[:limit].decode("utf-8-sig", errors="replace")
                if len(data) > limit:
                    text += "\n\n（僅顯示開頭 128 KB）"
            except OSError:
                text = "無法讀取文字檔。"
            self.text_preview.setPlainText(text)
            self.setCurrentWidget(self.text_preview)
        elif extension in MEDIA_EXTENSIONS and extension not in IMAGE_EXTENSIONS:
            if self.player is None:
                try:
                    self.create_video_preview()
                except ImportError:
                    self.image_preview.setText("目前無法載入影片播放器。")
                    self.setCurrentWidget(self.image_preview)
                    return
            self.image_preview.show_path(None)
            self.video_dimensions.hide()
            self.video_error.hide()
            self.play_button.setEnabled(True)
            self.setCurrentWidget(self.video_page)
            self.player.setSource(QUrl.fromLocalFile(path))
        else:
            self.image_preview.show_path(path)
            self.setCurrentWidget(self.image_preview)

    def toggle_playback(self):
        if self.player.isPlaying():
            self.player.pause()
        else:
            self.player.play()

    def play_clicked_item(self, item, column):
        if column == 0 and self.player is not None and self.currentWidget() is self.video_page:
            path = item.data(0, Qt.ItemDataRole.UserRole)
            if path and self.player.source() == QUrl.fromLocalFile(path):
                self.player.play()

    def update_video_position(self, position):
        if not self.seek.isSliderDown():
            self.seek.setValue(position)

    def update_video_dimensions(self):
        from PySide6.QtMultimedia import QMediaMetaData

        key = QMediaMetaData.Key.Resolution
        track = self.player.activeVideoTrack()
        tracks = self.player.videoTracks()
        size = tracks[track].value(key) if 0 <= track < len(tracks) else None
        if not isinstance(size, QSize) or size.isEmpty():
            size = self.player.metaData().value(key)
        if not isinstance(size, QSize) or size.isEmpty():
            size = self.video.videoSink().videoSize()
        if self.player.source().isEmpty() or size.isEmpty():
            self.video_dimensions.hide()
            return
        self.video_dimensions.setText(f"{size.width()} × {size.height()}")
        self.video_dimensions.show()

    def show_video_error(self, _error, _description):
        self.video_error.setText("無法播放這個影片。")
        self.video_error.show()
        self.play_button.setEnabled(False)

    def hideEvent(self, event):
        if self.player is not None and self.player.isPlaying():
            self.player.pause()
        super().hideEvent(event)
