#!/bin/bash
set -eo pipefail
cd "$(dirname "$0")"
export JAVA_HOME="${JAVA_HOME:-/opt/homebrew/opt/openjdk@17}"
sdk="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
export PATH="$JAVA_HOME/bin:$sdk/build-tools/36.0.0:$PATH"
lib="$sdk/platforms/android-36/android.jar"
mkdir -p build
private="$HOME/Library/Application Support/S1Voice"
umask 077
mkdir -p "$private"
if [ ! -e "$private/test.jks" ]; then
    openssl rand -hex 24 > "$private/signing.pass"
    keytool -genkeypair -keystore "$private/test.jks" -storepass:file "$private/signing.pass" -keypass:file "$private/signing.pass" -alias s1voice -keyalg RSA -keysize 2048 -validity 3650 -dname "CN=S1 Voice Test"
fi

build_apk() {
    local src="$1" name="$2" out
    out="$(mktemp -d build/apk.XXXXXX)"
    mkdir "$out/classes"
    aapt2 compile --dir android/res -o "$out/res.zip"
    local assets=()
    if [[ -d "$src/assets" ]]; then assets=(-A "$src/assets"); fi
    aapt2 link -I "$lib" "${assets[@]}" --manifest "$src/AndroidManifest.xml" -o "$out/base.apk" "$out/res.zip"
    javac -encoding UTF-8 -source 8 -target 8 -Xlint:-options -bootclasspath "$sdk/build-tools/36.0.0/core-lambda-stubs.jar:$lib" -d "$out/classes" "$src"/*.java
    d8 --min-api 26 --lib "$lib" --output "$out" "$out"/classes/io/github/sep1107/*/*.class
    (cd "$out" && zip -q base.apk classes.dex)
    zipalign -f 4 "$out/base.apk" "$out/aligned.apk"
    apksigner sign --ks "$private/test.jks" --ks-pass "file:$private/signing.pass" --out "build/$name.apk" "$out/aligned.apk"
    apksigner verify --verbose "build/$name.apk"
    shasum -a 256 "build/$name.apk"
}
if [[ "${1:-}" != "--voice-only" ]]; then build_apk keys S1Keys; fi
build_apk android S1Voice
