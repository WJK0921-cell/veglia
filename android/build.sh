#!/bin/bash
# Veglia · Android build. Copyright (c) 2026 Evelyn & River — CC BY-NC-SA 4.0.
#
# Builds the APK and signs it.
#
# Release signing (recommended) — set these, nothing is written to logs:
#   SHELL_KEYSTORE_BASE64     base64 of the .jks (CI path), or
#   SHELL_KEYSTORE_FILE       path to a .jks on this machine (local path)
#   SHELL_KEYSTORE_PASSWORD   keystore password
#   SHELL_KEY_ALIAS           key alias
#   SHELL_KEY_PASSWORD        key password
#
# With none of the above it falls back to a throwaway DEBUG key so you can
# side-load onto your own phone. Never distribute a debug-signed APK.
set -e

# --- toolchain ---------------------------------------------------------------
export JAVA_HOME=${JAVA_HOME:-/usr/lib/jvm/java-17-openjdk-amd64}
export ANDROID_HOME=${ANDROID_HOME:-$HOME/android-sdk}

# Prefer an explicit platform/build-tools, else the newest installed.
PLATFORM=${PLATFORM:-$(ls -d "$ANDROID_HOME"/platforms/android-* 2>/dev/null | sort -V | tail -1)/android.jar}
BUILD_TOOLS=${BUILD_TOOLS:-$(ls -d "$ANDROID_HOME"/build-tools/* 2>/dev/null | sort -V | tail -1)}

if [ ! -f "$PLATFORM" ] || [ ! -x "$BUILD_TOOLS/aapt2" ]; then
    echo "error: Android SDK not found (PLATFORM=$PLATFORM, BUILD_TOOLS=$BUILD_TOOLS)." >&2
    echo "       Set ANDROID_HOME, or PLATFORM / BUILD_TOOLS explicitly." >&2
    exit 1
fi
# ----------------------------------------------------------------------------

PROJECT="$(cd "$(dirname "$0")" && pwd)"
SRC=$PROJECT/app/src/main
OUT=$PROJECT/build
PKG_PATH=dev/veglia/companion

rm -rf $OUT
mkdir -p $OUT/gen $OUT/classes $OUT/apk $OUT/compiled_res

echo "=== Compiling resources ==="
$BUILD_TOOLS/aapt2 compile --dir $SRC/res -o $OUT/compiled_res/

echo "=== Linking resources ==="
$BUILD_TOOLS/aapt2 link \
    -o $OUT/apk/app.unsigned.apk \
    -I $PLATFORM \
    --manifest $SRC/AndroidManifest.xml \
    --java $OUT/gen \
    --auto-add-overlay \
    -R $OUT/compiled_res/*.flat

echo "=== Compiling Java ==="
find $SRC/java -name "*.java" > $OUT/sources.txt
echo "$OUT/gen/$PKG_PATH/R.java" >> $OUT/sources.txt
javac \
    -source 11 -target 11 -Xlint:-options \
    -classpath $PLATFORM \
    -d $OUT/classes \
    @$OUT/sources.txt

echo "=== Creating DEX ==="
$BUILD_TOOLS/d8 \
    --output $OUT/apk/ \
    --lib $PLATFORM \
    $(find $OUT/classes -name "*.class")

echo "=== Building APK ==="
cd $OUT/apk
cp app.unsigned.apk app.tmp.apk
zip -d app.tmp.apk classes.dex 2>/dev/null || true
zip -j app.tmp.apk classes.dex
mv app.tmp.apk app.unsigned.apk

echo "=== Aligning ==="
$BUILD_TOOLS/zipalign -f 4 app.unsigned.apk app.aligned.apk

# --- signing -----------------------------------------------------------------
# Resolve the release keystore. Base64 is decoded into the (gitignored) build
# directory and removed when the build finishes.
KEYSTORE_FILE=""
if [ -n "${SHELL_KEYSTORE_FILE:-}" ]; then
    KEYSTORE_FILE=$SHELL_KEYSTORE_FILE
elif [ -n "${SHELL_KEYSTORE_BASE64:-}" ]; then
    KEYSTORE_FILE=$OUT/release-signing.jks
    printf '%s' "$SHELL_KEYSTORE_BASE64" | base64 -d > "$KEYSTORE_FILE"
fi

if [ -n "$KEYSTORE_FILE" ]; then
    : "${SHELL_KEYSTORE_PASSWORD:?SHELL_KEYSTORE_PASSWORD is required for release signing}"
    : "${SHELL_KEY_ALIAS:?SHELL_KEY_ALIAS is required for release signing}"
    : "${SHELL_KEY_PASSWORD:?SHELL_KEY_PASSWORD is required for release signing}"
    KEYSTORE_ABS="$(cd "$(dirname "$KEYSTORE_FILE")" && pwd)/$(basename "$KEYSTORE_FILE")"

    echo "=== Signing (release) ==="
    # Passwords are handed to apksigner through the environment (env:VAR), so
    # they never appear on the command line or in build logs.
    $BUILD_TOOLS/apksigner sign \
        --ks "$KEYSTORE_ABS" \
        --ks-pass env:SHELL_KEYSTORE_PASSWORD \
        --key-pass env:SHELL_KEY_PASSWORD \
        --ks-key-alias "$SHELL_KEY_ALIAS" \
        --out $PROJECT/Veglia.apk \
        app.aligned.apk
else
    echo "=== Generating DEBUG signing key (throwaway; not for distribution) ==="
    DEBUG_KS=$OUT/debug.jks
    keytool -genkeypair -v \
        -keystore $DEBUG_KS \
        -keyalg RSA -keysize 2048 \
        -validity 10000 \
        -alias veglia \
        -storepass veglia-debug \
        -keypass veglia-debug \
        -dname "CN=Veglia Debug"

    echo "=== Signing (debug) ==="
    $BUILD_TOOLS/apksigner sign \
        --ks $DEBUG_KS \
        --ks-pass pass:veglia-debug \
        --key-pass pass:veglia-debug \
        --ks-key-alias veglia \
        --out $PROJECT/Veglia.apk \
        app.aligned.apk
fi

echo "=== Verifying signature ==="
$BUILD_TOOLS/apksigner verify --print-certs $PROJECT/Veglia.apk

# Never leave a decoded keystore behind.
if [ -n "${SHELL_KEYSTORE_BASE64:-}" ]; then
    rm -f "$OUT/release-signing.jks"
fi

echo ""
echo "=== Done! ==="
echo "APK: $PROJECT/Veglia.apk"
ls -lh $PROJECT/Veglia.apk
