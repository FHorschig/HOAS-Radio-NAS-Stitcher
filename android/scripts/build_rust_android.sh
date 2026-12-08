#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ANDROID_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${ANDROID_DIR}/.." && pwd)"
CRATE_DIR="${REPO_ROOT}/radio_program/radio_core"
JNI_LIBS_DIR="${ANDROID_DIR}/app/src/main/jniLibs"
KOTLIN_OUT_DIR="${ANDROID_DIR}/app/src/main/java"

# Locate Android NDK
SDK_DIR="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-/opt/android-sdk}}"
if [[ -n "${ANDROID_NDK_HOME:-}" && -d "${ANDROID_NDK_HOME}" ]]; then
    NDK_DIR="${ANDROID_NDK_HOME}"
else
    NDK_DIR="$(ls -d "${SDK_DIR}"/ndk/* 2>/dev/null | sort -V | tail -n 1 || true)"
fi

if [[ -z "${NDK_DIR}" || ! -d "${NDK_DIR}" ]]; then
    echo "ERROR: Android NDK not found. Set ANDROID_NDK_HOME or install via sdkmanager." >&2
    exit 1
fi

HOST_TAG="$(uname -s | tr '[:upper:]' '[:lower:]')-x86_64"
TOOLCHAIN="${NDK_DIR}/toolchains/llvm/prebuilt/${HOST_TAG}/bin"
if [[ ! -d "${TOOLCHAIN}" ]]; then
    echo "ERROR: NDK LLVM toolchain not found at ${TOOLCHAIN}" >&2
    exit 1
fi

API_LEVEL="${ANDROID_API_LEVEL:-26}"
echo "Using Android NDK: ${NDK_DIR} (API ${API_LEVEL})"

# Configure NDK clang linkers and C compilers for rusqlite/libsqlite3-sys
export CC_aarch64_linux_android="${TOOLCHAIN}/aarch64-linux-android${API_LEVEL}-clang"
export AR_aarch64_linux_android="${TOOLCHAIN}/llvm-ar"
export CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER="${CC_aarch64_linux_android}"

export CC_x86_64_linux_android="${TOOLCHAIN}/x86_64-linux-android${API_LEVEL}-clang"
export AR_x86_64_linux_android="${TOOLCHAIN}/llvm-ar"
export CARGO_TARGET_X86_64_LINUX_ANDROID_LINKER="${CC_x86_64_linux_android}"

cd "${CRATE_DIR}"

echo "Building radio_core for aarch64-linux-android (arm64-v8a)..."
cargo build --release --lib --target aarch64-linux-android

echo "Building radio_core for x86_64-linux-android (x86_64)..."
cargo build --release --lib --target x86_64-linux-android

mkdir -p "${JNI_LIBS_DIR}/arm64-v8a" "${JNI_LIBS_DIR}/x86_64"
cp "target/aarch64-linux-android/release/libradio_core.so" "${JNI_LIBS_DIR}/arm64-v8a/libradio_core.so"
cp "target/x86_64-linux-android/release/libradio_core.so" "${JNI_LIBS_DIR}/x86_64/libradio_core.so"

echo "Generating UniFFI Kotlin bindings..."
cargo run --bin uniffi-bindgen -- generate \
    --library "target/aarch64-linux-android/release/libradio_core.so" \
    --language kotlin \
    --out-dir "${KOTLIN_OUT_DIR}"

echo "Done! JNI libs -> ${JNI_LIBS_DIR}, Kotlin bindings -> ${KOTLIN_OUT_DIR}/uniffi/radio_core/"
