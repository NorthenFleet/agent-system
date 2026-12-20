#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
: "${JAVA_HOME:?Set JAVA_HOME to a JDK 17 installation}"
: "${BUILD_TOOLS:?Set BUILD_TOOLS to Android build-tools 35}"
: "${ANDROID_JAR:?Set ANDROID_JAR to Android platform 35 android.jar}"
: "${KEYSTORE:?Set KEYSTORE to the signing keystore path}"
: "${KS_PASS:?Set KS_PASS for apksigner}"
export KS_PASS PATH="$JAVA_HOME/bin:$PATH"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/classes" release
"$BUILD_TOOLS/aapt2" compile --dir res -o "$work/res.zip"
"$BUILD_TOOLS/aapt2" link -I "$ANDROID_JAR" --manifest AndroidManifest.xml -o "$work/base.apk" "$work/res.zip"
javac --release 8 -encoding UTF-8 -classpath "$ANDROID_JAR" -d "$work/classes" src/cn/research/companion/MainActivity.java
jar cf "$work/classes.jar" -C "$work/classes" .
"$BUILD_TOOLS/d8" --min-api 26 --lib "$ANDROID_JAR" --output "$work" "$work/classes.jar"
(cd "$work" && zip -q base.apk classes.dex)
"$BUILD_TOOLS/zipalign" -f 4 "$work/base.apk" "$work/aligned.apk"
out=release/research-companion-0.1.0.apk
"$BUILD_TOOLS/apksigner" sign --ks "$KEYSTORE" --ks-pass env:KS_PASS --v4-signing-enabled false --out "$work/signed.apk" "$work/aligned.apk"
"$BUILD_TOOLS/apksigner" verify --verbose "$work/signed.apk"
mv "$work/signed.apk" "$out"
