import os
import json
import base64
import pandas as pd
from flask import Flask, render_template, jsonify, request, send_from_directory
import subprocess
import sys
from pathlib import Path
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__,
            template_folder=os.path.join(BASE_DIR, 'templates'),
            static_folder=os.path.join(BASE_DIR, 'static'))
app.config['MAX_CONTENT_LENGTH'] = 32 * 1024 * 1024  # 32MB

UPLOAD_FOLDER   = os.path.join(BASE_DIR, "uploads")
OUTPUT_DIR      = os.path.join(BASE_DIR, "static", "images", "output")
TEMPLATE_PATH   = os.path.join(BASE_DIR, "static", "images", "template.jpg")
FONT_DIR        = os.path.join(BASE_DIR, "fonts")

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(os.path.join(BASE_DIR, "static", "images"), exist_ok=True)
os.makedirs(FONT_DIR, exist_ok=True)

# ════════════════════════════════════════════════════════════════════════════
#  OCRエンジン設定
#  "tesseract" : ローカル・無料（要Tesseractインストール）
#  "google"    : Google Cloud Vision API（高精度・有料、要APIキー）
#  "easyocr"   : Python製・無料・GPU対応・多言語対応（要easyocr）
#                pip install easyocr
#
#  環境変数 OCR_ENGINE で切り替え可能:
#    Windows : set OCR_ENGINE=easyocr
#    Mac/Lin : export OCR_ENGINE=easyocr
# ════════════════════════════════════════════════════════════════════════════
OCR_ENGINE = os.environ.get("OCR_ENGINE", "tesseract").lower()  # "tesseract", "google", or "easyocr"

# EasyOCR: リーダーをキャッシュして再利用（初回ロードは数秒かかる）
_easyocr_readers: dict = {}  # { (lang_tuple,): easyocr.Reader }

# Google Vision を使う場合: サービスアカウントキーのパス
#   export GOOGLE_APPLICATION_CREDENTIALS=/path/to/key.json
# または下記に直接パスを書いてもよい（コメントアウトを外す）
# os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = r"C:\path\to\your-key.json"

# ════════════════════════════════════════════════════════════════════════════
#  翻訳エンジン設定
#  "googletrans" : 非公式ライブラリ（無料・APIキー不要）
#                 pip install googletrans==4.0.0rc1
#  "google_api"  : Google Cloud Translation API v2（有料・高精度）
#                 pip install  # 標準 urllib のみ使用
#
#  環境変数 TRANSLATE_ENGINE で切り替え可能:
#    Windows : set TRANSLATE_ENGINE=google_api
#    Mac/Lin : export TRANSLATE_ENGINE=google_api
#
#  GPT テキスト補正:
#    OPENAI_API_KEY : OpenAI APIキー（必須）
#    GPT_MODEL      : 使用モデル（省略時: gpt-4o-mini）
#    GPT_CORRECTION : "0" で補正を無効化（省略時: 有効）
# ════════════════════════════════════════════════════════════════════════════
TRANSLATE_ENGINE         = os.environ.get("TRANSLATE_ENGINE", "googletrans").lower()  # "googletrans" or "google_api"
GOOGLE_TRANSLATE_API_KEY = os.environ.get("GOOGLE_TRANSLATE_API_KEY", "")
OPENAI_API_KEY           = os.environ.get("OPENAI_API_KEY", "")
GPT_MODEL                = os.environ.get("GPT_MODEL", "gpt-4o-mini")
GPT_CORRECTION_ENABLED   = os.environ.get("GPT_CORRECTION", "1") != "0"

# 全40言語（選択可能な最大セット）
ALL_LANGUAGES = [
    "ar","be","bg","bn","bs","ca","cs","da","de","el",
    "en","es","et","fa","fi","fr","he","hi","hr","hu","id",
    "it","ja","km","ko","mn","ms","my","nl","pl","pt",
    "ro","ru","sk","sv","th","tr","uk","vi","zh-CN","zh-HK"
]

# デフォルトは5言語のみ（フロントエンドの初期値として /get-languages で返す）
DEFAULT_LANGUAGES = ["ja", "en", "bn", "zh-CN", "ar"]

# LANGUAGES は全言語を保持（フォントマップ・generate側などで使用）
LANGUAGES = ALL_LANGUAGES

LANG_DEFAULT_FONTS = {
    "ar":    "NotoSansArabic-VariableFont_wdth,wght.ttf",
    "be":    "ariblk.ttf","bg":"ariblk.ttf",
    "bn":    "NotoSansBengali-VariableFont_wdth,wght.ttf",
    "bs":    "ariblk.ttf","ca":"ariblk.ttf","cs":"ariblk.ttf",
    "da":    "ariblk.ttf","de":"ariblk.ttf","el":"ariblk.ttf",
    "en":    "ariblk.ttf",
    "es":    "ariblk.ttf","et":"ariblk.ttf",
    "fa":    "arial.ttf",
    "fi":    "ariblk.ttf",
    "fr":    "ariblk.ttf",
    "he":    "arial.ttf",
    "hi":    "nirmala.ttc",
    "hr":    "ariblk.ttf","hu":"ariblk.ttf","id":"ariblk.ttf","it":"ariblk.ttf",
    "ja":    "NotoSansJP-VF.ttf",
    "km":    "Khmer-Regular.ttf",
    "ko":    "malgunbd.ttf",
    "mn":    "arial.ttf",
    "ms":    "ariblk.ttf",
    "my":    "NotoSansMyanmar-SemiBold.ttf",
    "nl":    "ariblk.ttf","pl":"ariblk.ttf","pt":"ariblk.ttf",
    "ro":    "ariblk.ttf","ru":"ariblk.ttf","sk":"ariblk.ttf","sv":"ariblk.ttf",
    "th":    "LeelaUIb.ttf",
    "tr":    "ariblk.ttf","uk":"ariblk.ttf",
    "vi":    "Montserrat-SemiBold.ttf",
    "zh-CN": "msyh.ttc",
    "zh-HK": "msyh.ttc",
}

def get_existing_fonts():
    fonts = []
    if os.path.isdir(FONT_DIR):
        for f in sorted(os.listdir(FONT_DIR)):
            if f.lower().endswith(('.ttf', '.otf', '.ttc')):
                fonts.append(f)
    return fonts

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/get-fonts', methods=['GET'])
def get_fonts():
    return jsonify({"status": "success", "fonts": get_existing_fonts()})

@app.route('/get-languages', methods=['GET'])
def get_languages():
    return jsonify({
        "status":            "success",
        "languages":         ALL_LANGUAGES,
        "default_languages": DEFAULT_LANGUAGES,
        "lang_fonts":        LANG_DEFAULT_FONTS,
    })

# ── 現在の OCR エンジン設定を返す ────────────────────────────────────────────
@app.route('/ocr-engine', methods=['GET'])
def get_ocr_engine():
    """現在有効な OCR エンジンを返す"""
    return jsonify({"status": "success", "engine": OCR_ENGINE})

@app.route('/ocr-engine', methods=['POST'])
def set_ocr_engine():
    """
    実行中に OCR エンジンを切り替える。
    body: { "engine": "tesseract" }  または  { "engine": "google" }
    """
    global OCR_ENGINE
    body   = request.get_json(silent=True) or {}
    engine = body.get("engine", "").lower()
    if engine not in ("tesseract", "google", "easyocr"):
        return jsonify({"status": "error",
                        "message": "engine は 'tesseract', 'google', または 'easyocr' を指定してください"}), 400
    OCR_ENGINE = engine
    return jsonify({"status": "success", "engine": OCR_ENGINE})

# ── 翻訳エンジン設定 エンドポイント ─────────────────────────────────────────────
@app.route('/translate-engine', methods=['GET'])
def get_translate_engine():
    """現在有効な翻訳エンジンを返す"""
    return jsonify({"status": "success", "engine": TRANSLATE_ENGINE})

@app.route('/translate-engine', methods=['POST'])
def set_translate_engine():
    """
    実行中に翻訳エンジンを切り替える。
    body: { "engine": "googletrans" }  または  { "engine": "google_api" }
    """
    global TRANSLATE_ENGINE
    body   = request.get_json(silent=True) or {}
    engine = body.get("engine", "").lower()
    if engine not in ("googletrans", "google_api"):
        return jsonify({"status": "error",
                        "message": "engine は 'googletrans' または 'google_api' を指定してください"}), 400
    TRANSLATE_ENGINE = engine
    return jsonify({"status": "success", "engine": TRANSLATE_ENGINE})

# ── GPT補正設定 エンドポイント ──────────────────────────────────────────────
@app.route('/gpt-correction', methods=['GET'])
def get_gpt_correction():
    return jsonify({
        "status":  "success",
        "enabled": GPT_CORRECTION_ENABLED,
        "model":   GPT_MODEL,
        "has_key": bool(OPENAI_API_KEY),
    })

@app.route('/gpt-correction', methods=['POST'])
def set_gpt_correction():
    global GPT_CORRECTION_ENABLED
    body = request.get_json(silent=True) or {}
    if "enabled" not in body:
        return jsonify({"status": "error", "message": "'enabled' が必要です"}), 400
    GPT_CORRECTION_ENABLED = bool(body["enabled"])
    return jsonify({"status": "success", "enabled": GPT_CORRECTION_ENABLED})

@app.route('/gpt-model', methods=['POST'])
def set_gpt_model():
    global GPT_MODEL
    body  = request.get_json(silent=True) or {}
    model = body.get("model", "").strip()
    if not model:
        return jsonify({"status": "error", "message": "'model' が必要です"}), 400
    GPT_MODEL = model
    return jsonify({"status": "success", "model": GPT_MODEL})

@app.route('/gpt-apikey', methods=['POST'])
def set_gpt_apikey():
    global OPENAI_API_KEY
    body   = request.get_json(silent=True) or {}
    apikey = body.get("apikey", "").strip()
    if not apikey:
        return jsonify({"status": "error", "message": "APIキーが空です"}), 400
    OPENAI_API_KEY = apikey
    os.environ["OPENAI_API_KEY"] = apikey
    return jsonify({"status": "success"})


@app.route('/upload-reference', methods=['POST'])
def upload_reference():
    if 'file' not in request.files:
        return jsonify({"status": "error", "message": "ファイルがありません"}), 400
    f = request.files['file']
    if not f.filename:
        return jsonify({"status": "error", "message": "ファイル名が空です"}), 400
    ext = Path(f.filename).suffix.lower()
    if ext not in ('.jpg', '.jpeg', '.png', '.webp'):
        return jsonify({"status": "error", "message": "JPG/PNG/WEBPのみ対応"}), 400
    save_path = os.path.abspath(os.path.join(UPLOAD_FOLDER, "reference" + ext))
    f.save(save_path)
    # Return as base64 data URL for display
    with open(save_path, "rb") as fp:
        b64 = base64.b64encode(fp.read()).decode()
    mime = "image/jpeg" if ext in ('.jpg', '.jpeg') else ("image/png" if ext == '.png' else "image/webp")
    return jsonify({"status": "success", "path": save_path,
                    "dataUrl": f"data:{mime};base64,{b64}"})

# ── Upload base template (no-text version for output) ───────────────────────
@app.route('/upload-template', methods=['POST'])
def upload_template():
    global TEMPLATE_PATH  # ← 関数の先頭で宣言する必要がある
    if 'file' not in request.files:
        return jsonify({"status": "error", "message": "ファイルがありません"}), 400
    f = request.files['file']
    ext = Path(f.filename).suffix.lower()
    if ext not in ('.jpg', '.jpeg', '.png', '.webp'):
        return jsonify({"status": "error", "message": "JPG/PNG/WEBPのみ対応"}), 400
    save_path = os.path.abspath(TEMPLATE_PATH.rsplit('.', 1)[0] + ext)
    f.save(save_path)
    # update TEMPLATE_PATH used by generator
    TEMPLATE_PATH = save_path
    with open(save_path, "rb") as fp:
        b64 = base64.b64encode(fp.read()).decode()
    mime = "image/jpeg" if ext in ('.jpg', '.jpeg') else ("image/png" if ext == '.png' else "image/webp")
    return jsonify({"status": "success", "dataUrl": f"data:{mime};base64,{b64}"})


# ════════════════════════════════════════════════════════════════════════════
#  OCR ユーティリティ
# ════════════════════════════════════════════════════════════════════════════

def _make_ocr_variants(crop_img):
    """
    OCR精度を上げるため、複数の前処理バリアントを生成して返す。
    Tesseract は前処理の良し悪しで結果が大きく変わるため、
    全バリアントを試して最も長い（最も多く読み取れた）結果を採用する。
    """
    import numpy as np
    from PIL import Image, ImageFilter, ImageEnhance, ImageOps

    # ── 解像度確保: 文字高さ最低 60px、短辺が小さければ 4 倍まで拡大 ──
    w, h = crop_img.size
    scale = 1
    if h < 60:
        scale = max(2, min(4, 60 // max(h, 1) + 1))
    elif h < 120:
        scale = 2
    if scale > 1:
        crop_img = crop_img.resize((w * scale, h * scale), Image.LANCZOS)

    gray = crop_img.convert("L")

    variants = []

    # 1. グレースケール（生）
    variants.append(gray)

    # 2. コントラスト強調
    enhanced = ImageEnhance.Contrast(gray).enhance(2.5)
    variants.append(enhanced)

    # 3. 反転（暗背景・明テキスト向け）
    variants.append(ImageOps.invert(gray))

    # 4. 反転 + コントラスト強調
    variants.append(ImageEnhance.Contrast(ImageOps.invert(gray)).enhance(2.5))

    # 5. Otsu 二値化（明背景・暗テキスト想定）
    import numpy as np
    arr = np.array(gray)
    threshold = arr.mean()
    binary = Image.fromarray(((arr > threshold) * 255).astype(np.uint8))
    variants.append(binary)

    # 6. Otsu 二値化 反転（暗背景想定）
    variants.append(ImageOps.invert(binary))

    # 7. シャープ + コントラスト
    sharpened = ImageEnhance.Contrast(
        gray.filter(ImageFilter.SHARPEN)
    ).enhance(2.0)
    variants.append(sharpened)

    return variants


def _ocr_tesseract(crop_img, pytesseract, dark_bg: bool, tess_lang: str) -> str:
    """
    複数の前処理バリアント × 複数 PSM × 言語候補 を全試行し、
    最も長いテキストを返す。
    """
    import logging

    variants  = _make_ocr_variants(crop_img)
    lang_list = tess_lang.split("|")  # 例: ["jpn+eng", "jpn", "eng"]

    # PSM: 6=ブロック, 7=1行, 11=スパース（レイアウトを仮定しない）
    psm_list = [7, 6, 11]

    best_text = ""
    for img_v in variants:
        for lang in lang_list:
            for psm in psm_list:
                config = f"--psm {psm} --oem 1"
                try:
                    raw = pytesseract.image_to_string(img_v, lang=lang, config=config)
                    text = " ".join(raw.split()).strip()
                    if len(text) > len(best_text):
                        best_text = text
                except Exception as e:
                    logging.debug(f"[Tesseract] variant failed lang={lang} psm={psm}: {e}")
                    continue
        # すでに十分な長さが得られたら早期終了（パフォーマンス最適化）
        if len(best_text) >= 4:
            break

    return best_text


def _ocr_google_vision(crop_img) -> str:
    """
    Google Cloud Vision API で OCR する。
    PIL Image を PNG bytes に変換して送信。
    事前準備:
      pip install google-cloud-vision
      set GOOGLE_APPLICATION_CREDENTIALS=C:\\path\\to\\key.json
    """
    import io
    try:
        from google.cloud import vision
    except ImportError:
        raise ImportError(
            "google-cloud-vision が未インストールです。"
            "'pip install google-cloud-vision' を実行してください。"
        )

    client = vision.ImageAnnotatorClient()

    buf = io.BytesIO()
    crop_img.save(buf, format="PNG")
    content = buf.getvalue()

    image    = vision.Image(content=content)
    response = client.text_detection(image=image)

    if response.error.message:
        raise RuntimeError(f"Google Vision API エラー: {response.error.message}")

    texts = response.text_annotations
    if texts:
        # texts[0].description は画像全体のテキスト（改行含む）
        return " ".join(texts[0].description.split())
    return ""


def _ocr_easyocr(crop_img, lang_hint: str = "") -> str:
    """
    EasyOCR で OCR する。
    - GPU が使える環境では自動的に GPU を使用。
    - Reader はグローバルキャッシュで再利用（初回ロード時のみ数秒かかる）。

    事前準備:
      pip install easyocr
      ※ GPU利用時は torch+CUDA も必要

    lang_hint: ISO 639-1 コード ("ja", "zh-CN" など)。
               指定がない場合は ja+en を自動選択。
    """
    import io, logging

    try:
        import easyocr
    except ImportError:
        raise ImportError(
            "easyocr が未インストールです。"
            "'pip install easyocr' を実行してください。"
        )

    # ── EasyOCR 言語コードへの変換マップ ────────────────────────────────────
    EASY_LANG_MAP: dict[str, list[str]] = {
        "ja": ["ja", "en"], "en": ["en"],
        "zh-CN": ["ch_sim", "en"], "zh-HK": ["ch_tra", "en"],
        "ko": ["ko", "en"],
        "ar": ["ar"], "fa": ["fa"],
        "hi": ["hi"], "bn": ["bn"], "my": ["my"], "th": ["th"],
        "ru": ["ru", "en"], "uk": ["uk", "en"], "be": ["be", "en"],
        "bg": ["bg", "en"], "el": ["el", "en"], "he": ["he"],
        "vi": ["vi", "en"], "km": ["en"],  # khmer は未対応のため英語フォールバック
        "mn": ["mn", "en"],
    }
    LATIN_LANGS = {
        "de", "fr", "es", "pt", "it", "nl", "pl", "cs", "sk",
        "ro", "hu", "hr", "bs", "ca", "da", "sv", "fi", "et",
        "id", "ms", "tr",
    }

    # 使用言語リストを決定
    if lang_hint and lang_hint in EASY_LANG_MAP:
        langs = EASY_LANG_MAP[lang_hint]
    elif lang_hint and lang_hint in LATIN_LANGS:
        langs = [lang_hint, "en"] if lang_hint != "en" else ["en"]
    else:
        langs = ["ja", "en"]  # デフォルト

    key = tuple(sorted(langs))
    if key not in _easyocr_readers:
        logging.info(f"[EasyOCR] Reader を初期化中: langs={langs}")
        _easyocr_readers[key] = easyocr.Reader(langs, gpu=False, verbose=False)
    reader = _easyocr_readers[key]

    buf = io.BytesIO()
    crop_img.save(buf, format="PNG")
    buf.seek(0)
    img_bytes = buf.getvalue()

    results = reader.readtext(img_bytes, detail=0, paragraph=True)
    text = " ".join(str(t).strip() for t in results if str(t).strip())
    return text


# ── OCR + analyse region ──────────────────────────────────────────────────────
@app.route('/analyse-region', methods=['POST'])
def analyse_region():
    """
    body: { "imagePath": "uploads/reference.jpg",
            "regions": [{"id":0,"x":10,"y":20,"w":200,"h":50}, ...],
            "engine": "tesseract"  # 省略時はサーバー設定 OCR_ENGINE を使用
          }
    Returns per-region: text, fontSize, color, decoration info

    【Tesseract 事前準備】
    1) Tesseract本体のインストール:
         Windows : https://github.com/UB-Mannheim/tesseract/wiki
         Mac     : brew install tesseract tesseract-lang
         Ubuntu  : sudo apt install tesseract-ocr tesseract-ocr-all
    2) pip install pytesseract pillow numpy

    【Google Vision 事前準備】
    1) GCP で Cloud Vision API を有効化
    2) サービスアカウントキー（JSON）をダウンロード
    3) 環境変数を設定:
         Windows : set GOOGLE_APPLICATION_CREDENTIALS=C:\\path\\to\\key.json
         Mac/Lin : export GOOGLE_APPLICATION_CREDENTIALS=/path/to/key.json
    4) pip install google-cloud-vision pillow numpy
    """
    from PIL import Image as PILImage
    import numpy as np

    body       = request.get_json(silent=True) or {}
    image_path = body.get("imagePath", "")
    regions    = body.get("regions", [])
    engine     = body.get("engine", OCR_ENGINE).lower()
    client_lang = body.get("lang", "").strip()
    # リクエスト単位で補正ON/OFFとモデルを上書き可能
    req_gpt_correction = body.get("gpt_correction", GPT_CORRECTION_ENABLED)
    req_gpt_model      = body.get("gpt_model",      GPT_MODEL)

    if engine not in ("tesseract", "google", "easyocr"):
        return jsonify({"status": "error",
                        "message": "engine は 'tesseract', 'google', または 'easyocr' を指定してください"}), 400

    if not image_path or not os.path.exists(image_path):
        return jsonify({"status": "error",
                        "message": f"画像ファイルが見つかりません: '{image_path}'"}), 404

    try:
        full_img     = PILImage.open(image_path).convert("RGB")
        img_np       = np.array(full_img)
        img_w, img_h = full_img.size
    except Exception as e:
        return jsonify({"status": "error", "message": f"画像読み込みエラー: {e}"}), 500

    # ── Tesseract セットアップ（engine == "tesseract" のときのみ） ──────────
    pytesseract    = None
    lang_str       = "eng"
    available_langs = []
    if engine == "tesseract":
        try:
            import pytesseract as _pytesseract
            pytesseract = _pytesseract
        except ImportError:
            return jsonify({"status": "error",
                            "message": "pytesseract が未インストールです。"
                                       "'pip install pytesseract numpy pillow' を実行してください。"}), 500

        # Windows の場合: tesseract.exe のパスを明示
        TESSERACT_CMD = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
        if os.path.exists(TESSERACT_CMD):
            pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

        # インストール済み言語パックを動的に取得
        def _get_available_tess_langs() -> list[str]:
            try:
                return pytesseract.get_languages(config='')
            except Exception:
                return []

        available_langs = _get_available_tess_langs()

        PREFERRED_LANGS = [
            "jpn", "eng", "chi_sim", "chi_tra", "kor",
            "ara", "tha", "hin", "rus", "vie", "ben",
            "khm", "mya", "fas", "heb",
        ]
        active_langs = [l for l in PREFERRED_LANGS if l in available_langs]
        if not active_langs:
            active_langs = ["eng"]

        # 候補1: jpn+eng（どちらもある場合のみ）
        # 候補2: jpnのみ
        # 候補3: engのみ（最終フォールバック）
        # ＊全言語の + 結合は1つでも未インストールだとエラーになるため使わない
        lang_candidates = []
        has_jpn = "jpn" in active_langs
        has_eng = "eng" in active_langs
        if has_jpn and has_eng:
            lang_candidates.append("jpn+eng")
        if has_jpn:
            lang_candidates.append("jpn")
        if has_eng:
            lang_candidates.append("eng")
        # jpnもengもない場合は active_langs を1つずつ追加
        if not lang_candidates:
            lang_candidates = list(active_langs)
        lang_str = "|".join(lang_candidates)

        # フロントで言語指定がある場合は上書き（インストール済みか確認してから）
        if client_lang:
            requested = [l for l in client_lang.split("+") if l]
            valid = [l for l in requested if l in available_langs]
            if valid:
                lang_str = "+".join(valid)

        # 日本語データが未インストールなら警告をログに出す
        if "jpn" not in available_langs:
            app.logger.warning(
                "[Tesseract] 日本語データ(jpn)が未インストールです。"
                "英語のみで読み取ります。日本語を読み取るには: "
                "sudo apt-get install tesseract-ocr-jpn"
            )

    # ── Google Vision 接続確認（engine == "google" のときのみ） ───────────
    if engine == "google":
        try:
            from google.cloud import vision  # noqa: F401
        except ImportError:
            return jsonify({"status": "error",
                            "message": "google-cloud-vision が未インストールです。"
                                       "'pip install google-cloud-vision' を実行してください。"}), 500
        if not os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
            return jsonify({"status": "error",
                            "message": "GOOGLE_APPLICATION_CREDENTIALS 環境変数が未設定です。"
                                       "サービスアカウントキーのパスを設定してください。"}), 500

    # ── EasyOCR 接続確認（engine == "easyocr" のときのみ） ───────────────
    if engine == "easyocr":
        try:
            import easyocr  # noqa: F401
        except ImportError:
            return jsonify({"status": "error",
                            "message": "easyocr が未インストールです。"
                                       "'pip install easyocr' を実行してください。"}), 500

    def dominant_text_color(crop_np) -> tuple[str, bool]:
        gray   = np.mean(crop_np, axis=2)
        median = float(np.median(gray))
        dark_bg = median < 127

        if dark_bg:
            mask = gray > (median * 1.4 + 20)
        else:
            mask = gray < (median * 0.6)

        if mask.sum() == 0:
            color = "#FFFFFF" if dark_bg else "#000000"
        else:
            mean_c = crop_np[mask].mean(axis=0).astype(int)
            color = "#{:02X}{:02X}{:02X}".format(
                int(mean_c[0]), int(mean_c[1]), int(mean_c[2])
            )
        return color, dark_bg

    def estimate_font_size(region_h: int, text: str) -> int:
        lines = max(1, text.count("\n") + 1)
        return max(8, int(region_h * 0.75 / lines))

    result = []
    for r in regions:
        rid = r.get("id", 0)
        rx  = max(0, int(r.get("x", 0)))
        ry  = max(0, int(r.get("y", 0)))
        rw  = int(r.get("w", 100))
        rh  = int(r.get("h", 50))
        x2  = min(img_w, rx + rw)
        y2  = min(img_h, ry + rh)

        empty_result = {
            "id": rid, "text": "", "fontSize": 36,
            "color": "#FFFFFF", "outline": False, "outlineColor": "#000000",
            "shadow": False, "shadowColor": "#000000",
            "glow": False, "glowColor": "#FFFFFF",
            "bold": False, "fontGuess": "sans-serif"
        }

        if x2 <= rx or y2 <= ry:
            result.append(empty_result)
            continue

        crop_np  = img_np[ry:y2, rx:x2]
        crop_img = PILImage.fromarray(crop_np)

        # テキスト色・背景判定
        color, dark_bg = dominant_text_color(crop_np)

        # ── OCR（エンジン切り替え） ────────────────────────────────────────
        text = ""
        if engine == "tesseract":
            text = _ocr_tesseract(crop_img, pytesseract, dark_bg, lang_str)
        elif engine == "easyocr":
            try:
                text = _ocr_easyocr(crop_img, lang_hint=client_lang)
            except Exception as e:
                text = ""
                app.logger.warning(f"EasyOCR エラー (region {rid}): {e}")
        else:  # google
            try:
                text = _ocr_google_vision(crop_img)
            except Exception as e:
                # Vision API エラーは個別リージョンを空にして続行
                text = ""
                app.logger.warning(f"Google Vision OCR エラー (region {rid}): {e}")

        font_size  = estimate_font_size(rh, text)
        brightness = float(np.mean(crop_np))

        result.append({
            "id":           rid,
            "text":         text,
            "fontSize":     font_size,
            "color":        color,
            "outline":      False,
            "outlineColor": "#000000",
            "shadow":       brightness < 80,
            "shadowColor":  "#000000",
            "glow":         False,
            "glowColor":    "#FFFFFF",
            "bold":         False,
            "fontGuess":    "sans-serif",
            "ocrEngine":    engine,   # どのエンジンで読んだか記録
        })

    # ── OCR後 GPT テキスト補正 ───────────────────────────────────────────────
    # 全リージョンのテキストをまとめて1リクエストで補正
    if req_gpt_correction and result:
        ocr_texts = [r["text"] for r in result]
        corrected = _gpt_correct_texts(ocr_texts, model=req_gpt_model)
        for r, t in zip(result, corrected):
            r["text"] = t
            r["gpt_corrected"] = True
            rh_val = int(next(
                (reg.get("h", 50) for reg in regions if reg.get("id") == r["id"]),
                50
            ))
            r["fontSize"] = estimate_font_size(rh_val, t)

    lang_warning = ""
    if engine == "tesseract" and "jpn" not in available_langs:
        lang_warning = "日本語データ(jpn)が未インストールのため英語のみで読み取りました。インストール: sudo apt-get install tesseract-ocr-jpn"

    debug_info: dict = {}
    if engine == "tesseract":
        debug_info = {
            "lang_str":        lang_str,
            "available_langs": available_langs,
        }
    elif engine == "easyocr":
        debug_info = {
            "lang_hint": client_lang or "(自動: ja+en)",
            "cached_readers": [list(k) for k in _easyocr_readers.keys()],
        }

    return jsonify({
        "status":          "success",
        "regions":         result,
        "engine":          engine,
        "gpt_correction":  req_gpt_correction and bool(OPENAI_API_KEY),
        "lang_warning":    lang_warning,
        "debug":           debug_info,
    })


# ── Google Cloud Translation API 言語コードマッピング ─────────────────────────
# Google Translation API v2 は BCP-47 タグをそのまま受け付ける。
# ヘブライ語のみ旧コード "iw" が必要。
GTRANS_LANG_MAP = {
    "ar":"ar",   "be":"be",   "bg":"bg",   "bn":"bn",   "bs":"bs",
    "ca":"ca",   "cs":"cs",   "da":"da",   "de":"de",   "el":"el",
    "en":"en",   "es":"es",   "et":"et",   "fa":"fa",   "fi":"fi",   "fr":"fr",
    "he":"iw",   "hi":"hi",   "hr":"hr",   "hu":"hu",   "id":"id",
    "it":"it",   "ja":"ja",   "km":"km",   "ko":"ko",   "mn":"mn",
    "ms":"ms",   "my":"my",   "nl":"nl",   "pl":"pl",   "pt":"pt",
    "ro":"ro",   "ru":"ru",   "sk":"sk",   "sv":"sv",   "th":"th",
    "tr":"tr",   "uk":"uk",   "vi":"vi",   "zh-CN":"zh-CN", "zh-HK":"zh-TW",
}

# ── googletrans（非公式・無料） ───────────────────────────────────────────────

def _googletrans_translate_texts(texts: list[str], target_lang: str) -> list[str]:
    """
    googletrans ライブラリで翻訳する（無料・APIキー不要）。
    レート制限があるため1件ずつ翻訳する。
    """
    import logging
    try:
        from googletrans import Translator
    except ImportError:
        raise ImportError(
            "googletrans が未インストールです。"
            "'pip install googletrans==4.0.0rc1' を実行してください。"
        )

    non_empty_idx  = [i for i, t in enumerate(texts) if t.strip()]
    non_empty_txts = [texts[i] for i in non_empty_idx]

    if not non_empty_txts:
        return texts[:]

    result = texts[:]
    translator = Translator()
    for list_idx, orig_idx in enumerate(non_empty_idx):
        try:
            r = translator.translate(non_empty_txts[list_idx], dest=target_lang)
            if r and r.text:
                result[orig_idx] = r.text
        except Exception as e:
            logging.warning(f"[googletrans] {target_lang} idx={list_idx}: {e}")
    return result


# ── Google Cloud Translation API (v2 / Basic) ────────────────────────────────

def _google_translate_texts(texts: list[str], target_lang: str) -> list[str]:
    """
    Google Cloud Translation API v2 でテキストをバッチ翻訳する。
    空文字列はスキップして元のまま返す。
    """
    import urllib.request, urllib.parse, urllib.error

    if not GOOGLE_TRANSLATE_API_KEY:
        raise RuntimeError(
            "GOOGLE_TRANSLATE_API_KEY 環境変数が未設定です。"
            "Google Cloud Console で Translation API キーを取得して設定してください。"
        )

    # 空テキストのインデックスを記録し、APIには非空のみ送る
    non_empty_idx  = [i for i, t in enumerate(texts) if t.strip()]
    non_empty_txts = [texts[i] for i in non_empty_idx]

    if not non_empty_txts:
        return texts[:]  # 全部空なら何もしない

    url = "https://translation.googleapis.com/language/translate/v2"
    payload = json.dumps({
        "q":      non_empty_txts,
        "target": target_lang,
        "format": "text",
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{url}?key={GOOGLE_TRANSLATE_API_KEY}",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    translated = [item["translatedText"] for item in data["data"]["translations"]]

    # 元のリストに結果を戻す
    result = texts[:]
    for idx, t in zip(non_empty_idx, translated):
        result[idx] = t
    return result


# ── GPT テキスト補正 ──────────────────────────────────────────────────────────

def _gpt_correct_texts(texts: list[str], model: str = None) -> list[str]:
    """
    OpenAI Chat Completions API でOCR結果を補正する。
    """
    import urllib.request, urllib.error
    import logging

    use_model = model or GPT_MODEL

    if not OPENAI_API_KEY:
        logging.warning("[GPT] OPENAI_API_KEY 未設定のため補正をスキップします。")
        return texts[:]

    non_empty_idx  = [i for i, t in enumerate(texts) if t.strip()]
    non_empty_txts = [texts[i] for i in non_empty_idx]

    if not non_empty_txts:
        return texts[:]

    # 各テキストを番号付きリストにまとめて1リクエストで補正
    numbered = "\n".join(f"{i+1}. {t}" for i, t in enumerate(non_empty_txts))
    system_prompt = (
        "You are an expert OCR post-correction editor specializing in Japanese and English. "
        "The source images are Japanese or English thumbnail texts (titles, labels, slogans). "
        "OCR often introduces errors such as: misread kanji/kana, confused characters (e.g. '0'→'O', "
        "'ー'→'一', 'ロ'→'口'), broken spacing, stray symbols, merged or split words, "
        "and incorrect punctuation. "
        "Your task:\n"
        "1. Fix OCR errors and restore the most likely intended Japanese or English text.\n"
        "2. Keep the original language — do NOT translate between Japanese and English.\n"
        "3. Keep the text short and concise (these are short display texts).\n"
        "4. Return ONLY the corrected numbered list in the same format, "
        "   with no extra explanation or commentary."
    )

    payload = json.dumps({
        "model":    use_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": numbered},
        ],
        "temperature": 0.2,
        "max_tokens":  1024,
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=payload,
        headers={
            "Content-Type":  "application/json",
            "Authorization": f"Bearer {OPENAI_API_KEY}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        reply = data["choices"][0]["message"]["content"].strip()

        # "1. text\n2. text\n..." を解析
        corrected = {}
        for line in reply.splitlines():
            line = line.strip()
            if not line:
                continue
            dot = line.find(".")
            if dot > 0 and line[:dot].isdigit():
                num = int(line[:dot]) - 1
                corrected[num] = line[dot+1:].strip()

        result = texts[:]
        for list_idx, orig_idx in enumerate(non_empty_idx):
            if list_idx in corrected:
                result[orig_idx] = corrected[list_idx]
        return result

    except Exception as e:
        logging.warning(f"[GPT] テキスト補正エラー: {e} — 元テキストを使用します")
        return texts[:]


# ── 翻訳後フォントサイズ自動調整 ─────────────────────────────────────────────

def _fit_fontsize_for_region(text: str, font_name: str, region_w: int, region_h: int,
                              start_size: int = 200, min_size: int = 6) -> int:
    """
    テキストが region_w x region_h に収まる最大フォントサイズを返す。
    フォントが見つからない場合はヒューリスティックで推定する。
    """
    from PIL import ImageFont

    FONT_DIR = "fonts"
    candidates = [
        font_name,
        os.path.join(FONT_DIR, os.path.basename(font_name)),
        f"/usr/share/fonts/truetype/{os.path.basename(font_name)}",
        f"/Library/Fonts/{os.path.basename(font_name)}",
        f"C:/Windows/Fonts/{os.path.basename(font_name)}",
    ]

    def load_font(size):
        for path in candidates:
            try:
                return ImageFont.truetype(path, size)
            except (IOError, OSError):
                continue
        return None

    def measure(font, t):
        bbox = font.getbbox(t)
        return bbox[2] - bbox[0], bbox[3] - bbox[1]

    # フォントが使えればバイナリサーチ
    if region_w > 0 and region_h > 0 and load_font(40) is not None:
        lo, hi = min_size, min(start_size, region_h * 2)
        best = min_size
        while lo <= hi:
            mid = (lo + hi) // 2
            f = load_font(mid)
            if f is None:
                break
            w, h = measure(f, text)
            if w <= region_w and h <= region_h:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    # フォールバック: 文字数・エリア面積からヒューリスティック推定
    if not text or region_w <= 0 or region_h <= 0:
        return max(min_size, int(region_h * 0.75))
    char_w_estimate = region_w / max(len(text), 1)
    size = int(min(char_w_estimate * 1.2, region_h * 0.9))
    return max(min_size, min(size, start_size))


# ── 1言語分の翻訳 + GPT補正（並列実行用） ─────────────────────────────────────

def _translate_one_lang(lang: str, regions: list, engine: str = None) -> tuple[str, list]:
    """
    選択されたエンジンで翻訳する（GPT補正はOCR直後に実施済み）。
    engine: "googletrans" | "google_api" | None（Noneの場合はグローバル TRANSLATE_ENGINE を使用）
    エラーが起きても元テキストにフォールバックする。
    """
    import logging
    use_engine = (engine or TRANSLATE_ENGINE).lower()
    gt_lang    = GTRANS_LANG_MAP.get(lang, lang)

    texts = [str(r.get("text", "")).strip() for r in regions]

    if use_engine == "googletrans":
        try:
            texts = _googletrans_translate_texts(texts, gt_lang)
        except Exception as e:
            logging.warning(f"[googletrans] {lang}: {e} — 元テキストを使用します")
    else:  # google_api
        try:
            texts = _google_translate_texts(texts, gt_lang)
        except Exception as e:
            logging.warning(f"[Google API] {lang}: {e} — 元テキストを使用します")

    lang_regions = []
    for r, t in zip(regions, texts):
        font_name = LANG_DEFAULT_FONTS.get(lang, "ariblk.ttf")
        rw = int(r.get("w", 0))
        rh = int(r.get("h", 0))
        orig_size = int(r.get("fontSize", 36))
        # 翻訳後テキストでエリアに収まるフォントサイズを再計算
        if rw > 0 and rh > 0 and t:
            fitted = _fit_fontsize_for_region(t, font_name, rw, rh, start_size=orig_size)
        else:
            fitted = orig_size
        lang_regions.append({
            **r,
            "text":     t,
            "font":     font_name,
            "fontSize": fitted,
            "lang":     lang,
        })
    return lang, lang_regions


@app.route('/translate', methods=['POST'])
def translate():
    """
    body: { "regions": [{"id":0,"text":"Hello","fontSize":48,...}, ...] }
    Returns: { "translations": { "ar": [{"id":0,"text":"...","fontSize":48,...}], ... } }

    処理フロー:
      1) 選択された翻訳エンジン（googletrans / Google Cloud Translation API）でバッチ翻訳
         ※ GPT補正は /analyse-region (OCR直後) で実施済み
      2) 言語ごとに ThreadPoolExecutor で並列処理（最大10スレッド）

    body パラメータ:
      engine       : "googletrans" | "google_api"（省略時はサーバー設定 TRANSLATE_ENGINE）
      target_langs : 翻訳対象言語コードのリスト（省略時は DEFAULT_LANGUAGES）
      regions      : OCR済みリージョン情報のリスト（必須）
    """
    body         = request.get_json(silent=True) or {}
    regions      = body.get("regions", [])
    # リクエストごとにエンジンを上書き可能（省略時はサーバー設定を使用）
    engine       = body.get("engine", TRANSLATE_ENGINE).lower()
    if engine not in ("googletrans", "google_api"):
        engine = TRANSLATE_ENGINE

    # google_api の場合はAPIキーが必須
    if engine == "google_api" and not GOOGLE_TRANSLATE_API_KEY:
        return jsonify({
            "status":  "error",
            "message": "GOOGLE_TRANSLATE_API_KEY 環境変数が未設定です。"
                       "Google Cloud Console で Translation API キーを取得するか、"
                       "翻訳エンジンを googletrans に切り替えてください。"
        }), 500

    # googletrans の場合はライブラリ存在確認
    if engine == "googletrans":
        try:
            from googletrans import Translator  # noqa: F401
        except ImportError:
            return jsonify({
                "status":  "error",
                "message": "googletrans が未インストールです。"
                           "'pip install googletrans==4.0.0rc1' を実行してください。"
            }), 500

    # フロントから選択された言語リストを受け取る。省略時は DEFAULT_LANGUAGES を使用。
    target_langs = body.get("target_langs", DEFAULT_LANGUAGES)
    # 不正なコードを除外
    target_langs = [l for l in target_langs if l in ALL_LANGUAGES]
    if not target_langs:
        target_langs = DEFAULT_LANGUAGES

    if not regions:
        return jsonify({"status": "error", "message": "regions が空です"}), 400

    try:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        result = {}
        with ThreadPoolExecutor(max_workers=10) as executor:
            futures = {
                executor.submit(_translate_one_lang, lang, regions, engine): lang
                for lang in target_langs
            }
            for future in as_completed(futures):
                try:
                    lang, lang_regions = future.result()
                    result[lang] = lang_regions
                except Exception as e:
                    lang = futures[future]
                    font_name = LANG_DEFAULT_FONTS.get(lang, "ariblk.ttf")
                    result[lang] = [
                        {
                            **r,
                            "font": font_name,
                            "lang": lang,
                            "fontSize": _fit_fontsize_for_region(
                                str(r.get("text", "")), font_name,
                                int(r.get("w", 0)), int(r.get("h", 0)),
                                start_size=int(r.get("fontSize", 36))
                            ) if r.get("w") and r.get("h") else r.get("fontSize", 36),
                        }
                        for r in regions
                    ]

        return jsonify({
            "status":         "success",
            "translations":   result,
            "engine":         engine,
            "gpt_correction": GPT_CORRECTION_ENABLED,
        })
    except Exception as e:
        import traceback
        return jsonify({"status": "error", "message": str(e), "trace": traceback.format_exc()}), 500


# ── Generate thumbnails ──────────────────────────────────────────────────────
@app.route('/generate-all', methods=['POST'])
def generate_all():
    try:
        body         = request.get_json(silent=True) or {}
        translations = body.get("translations", {})
        tmpl_path    = body.get("templatePath", TEMPLATE_PATH)

        if not os.path.exists(tmpl_path):
            return jsonify({"status": "error", "message": f"テンプレートが見つかりません: {tmpl_path}"}), 404

        payload = json.dumps({
            "templatePath": tmpl_path,
            "translations": translations
        }, ensure_ascii=False)

        generate_script = os.path.join(BASE_DIR, "generate_thum.py")
        result = subprocess.run(
            [sys.executable, generate_script, "--payload-json", payload],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=BASE_DIR
        )
        stdout = result.stdout or ""
        stderr = result.stderr or ""

        if result.returncode == 0:
            results = []
            for line in stdout.splitlines():
                if line.startswith("RESULTS_JSON:"):
                    try:
                        results = json.loads(line[len("RESULTS_JSON:"):])
                    except Exception:
                        pass
                    break
            return jsonify({"status": "success", "message": "完了", "log": stdout, "results": results})
        else:
            return jsonify({"status": "error", "message": stderr.strip() or "不明なエラー", "log": stdout}), 500
    except Exception as e:
        import traceback
        return jsonify({"status": "error", "message": str(e), "log": traceback.format_exc()}), 500

@app.route('/download-zip', methods=['POST'])
def download_zip():
    """
    生成済みサムネイルをまとめてZIPでダウンロードする。
    body: { "files": ["thumbnail_ja.jpg", "thumbnail_en.jpg", ...] }
    省略時は OUTPUT_DIR 内の全 .jpg を対象とする。
    """
    import io, zipfile
    body = request.get_json(silent=True) or {}
    requested = body.get("files", [])

    # ファイルリストが指定されていなければ全件
    if requested:
        files = [f for f in requested if os.path.exists(os.path.join(OUTPUT_DIR, os.path.basename(f)))]
    else:
        files = [f for f in os.listdir(OUTPUT_DIR) if f.lower().endswith('.jpg')]

    if not files:
        return jsonify({"status": "error", "message": "ダウンロード対象のファイルがありません"}), 404

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for fname in files:
            fpath = os.path.join(OUTPUT_DIR, os.path.basename(fname))
            if os.path.exists(fpath):
                zf.write(fpath, os.path.basename(fname))
    buf.seek(0)

    from flask import send_file
    return send_file(
        buf,
        mimetype='application/zip',
        as_attachment=True,
        download_name='thumbnails.zip'
    )

@app.route('/static/images/output/<path:filename>')
def serve_output(filename):
    return send_from_directory(OUTPUT_DIR, filename)

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=False)