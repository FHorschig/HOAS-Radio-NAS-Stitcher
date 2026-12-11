FROM rust:1-slim AS rust-builder

WORKDIR /build/radio_core
COPY radio_core/Cargo.toml radio_core/Cargo.lock* ./
COPY radio_core/bindgen ./bindgen

RUN mkdir -p src && echo "" > src/lib.rs \
    && cargo build --release --lib \
    && cargo build --release -p uniffi-bindgen \
    && rm -rf src target/release/libradio_core.* target/release/deps/libradio_core* target/release/.fingerprint/radio_core-*

COPY radio_core/src ./src
RUN touch src/lib.rs \
    && cargo build --release --lib \
    && mkdir -p /build/radio_core_py \
    && cargo run --release -p uniffi-bindgen -- generate \
        --library target/release/libradio_core.so \
        --language python \
        --out-dir /build/radio_core_py \
    && test -s /build/radio_core_py/radio_core.py \
    && cp target/release/libradio_core.so /build/radio_core_py/libradio_core.so \
    && strip --strip-unneeded /build/radio_core_py/libradio_core.so \
    && touch /build/radio_core_py/__init__.py

FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY --from=rust-builder /build/radio_core_py /app/radio_core_py
COPY app /app/app

EXPOSE 8000 8099

CMD ["python", "-m", "app.main"]
