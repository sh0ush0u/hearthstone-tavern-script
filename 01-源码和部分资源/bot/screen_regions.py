"""识别统一在 1280×720 上进行，操作坐标映射回控制器的实际截图尺寸。"""
import cv2
import numpy as np

REF_WIDTH, REF_HEIGHT = 1280, 720


def read_reference(path):
    """读取本地识别样本。窗口截图只取游戏画面，控制器截图无需裁剪。"""
    try:
        image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    except (OSError, cv2.error):
        return None
    if image is not None and path.name == "journal_window.png":
        # 这张 2560×1396 样本包括 MuMu 标题栏、左右黑边和底边。
        if image.shape[:2] != (1396, 2560):
            return None
        image = image[40:1392, 75:2485]
    return image


def reference_image(img):
    h, w = img.shape[:2]
    if (w, h) == (REF_WIDTH, REF_HEIGHT):
        return img
    return cv2.resize(img, (REF_WIDTH, REF_HEIGHT), interpolation=cv2.INTER_AREA)


def scale_coords(screenshot, *points):
    h, w = screenshot.shape[:2]
    return [(round(x * w / REF_WIDTH), round(y * h / REF_HEIGHT)) for x, y in points]


MAIN_MENU = (640, 580)
HERO_SELECT_SECOND = (534, 300)
HERO_CONFIRM_BTN = (644, 568)
GAME_END_TAP = (580, 212)
HERO_POWER = (760, 550)
TAVERN_UPGRADE = (530, 135)
TAVERN_REFRESH = (754, 138)
BUY_TO = (640, 648)
PLAY_TO = (640, 390)
SELL_TO = (640, 160)
