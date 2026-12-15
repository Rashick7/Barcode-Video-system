[app]
title = Barcode Video System
package.name = barcodevideo
package.domain = org.barcodevideo
version = 0.1.0

# Whole repo is the source tree: root main.py detects Android and runs android/main.py,
# which uses the shared core/ and config.py.
source.dir = .
source.include_exts = py,png,jpg,kv,json
source.exclude_dirs = .github, bin, .buildozer, __pycache__, tests, desktop, docs, logs, data, Video_Library
source.exclude_patterns = *.md, *.bat, *.yml

# Pure-python libraries (qrcode, reportlab, charset-normalizer) are installed by pip inside p4a.
# ffpyplayer gives Kivy's Video widget an FFmpeg backend (MP4/AVI/MOV/MKV).
requirements = python3,kivy==2.3.0,ffpyplayer,plyer,pyjnius,android,pillow,qrcode,reportlab,charset-normalizer

orientation = landscape
fullscreen = 0

# Android 11 = API 30. minapi 24 keeps Android 7+ working; the app runs on Android 11 and newer.
android.api = 30
android.minapi = 24
android.ndk = 25b
android.archs = arm64-v8a, armeabi-v7a
android.accept_sdk_license = True
android.wakelock = True
# Videos live in the app's own storage, so no permission is needed for the library itself.
# READ_EXTERNAL_STORAGE is only used to import a video picked from shared storage.
android.permissions = READ_EXTERNAL_STORAGE

# Use the PyPI ReportLab source through our local recipe; upstream hg downloads return HTTP 403.
p4a.local_recipes = p4a_recipes
p4a.branch = v2024.01.21

[buildozer]
log_level = 2
warn_on_root = 0
