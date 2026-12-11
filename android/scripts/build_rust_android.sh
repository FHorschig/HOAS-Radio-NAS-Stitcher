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

ANDROID_ABIS="${ANDROID_ABIS:-arm64-v8a x86_64}"
BINDGEN_LIB=""

for abi in ${ANDROID_ABIS}; do
    case "${abi}" in
        arm64-v8a) target="aarch64-linux-android" ;;
        x86_64) target="x86_64-linux-android" ;;
        *)
            echo "ERROR: Unsupported ABI '${abi}' in ANDROID_ABIS" >&2
            exit 1
            ;;
    esac
    echo "Building radio_core for ${target} (${abi})..."
    cargo build --release --lib --target "${target}"
    mkdir -p "${JNI_LIBS_DIR}/${abi}"
    built_so="target/${target}/release/libradio_core.so"
    cp "${built_so}" "${JNI_LIBS_DIR}/${abi}/libradio_core.so"
    "${TOOLCHAIN}/llvm-strip" --strip-unneeded "${JNI_LIBS_DIR}/${abi}/libradio_core.so"
    if [[ -z "${BINDGEN_LIB}" ]]; then
        BINDGEN_LIB="${built_so}"
    fi
done

echo "Generating UniFFI Kotlin bindings..."
KOTLIN_FILE="${KOTLIN_OUT_DIR}/uniffi/radio_core/radio_core.kt"
rm -f "${KOTLIN_FILE}"
cargo run --release -p uniffi-bindgen -- generate \
    --library "${BINDGEN_LIB}" \
    --language kotlin \
    --out-dir "${KOTLIN_OUT_DIR}"

if [[ ! -s "${KOTLIN_FILE}" ]]; then
    echo "ERROR: UniFFI did not generate ${KOTLIN_FILE}" >&2
    exit 1
fi

echo "Done! JNI libs -> ${JNI_LIBS_DIR}, Kotlin bindings -> ${KOTLIN_OUT_DIR}/uniffi/radio_core/"
