FROM rust:1-slim AS rust-builder

WORKDIR /build/radio_core
COPY radio_core/Cargo.toml radio_core/Cargo.lock* ./
COPY radio_core/src ./src

RUN cargo build --release --lib \
    && mkdir -p /build/radio_core_py \
    && cargo run --bin uniffi-bindgen -- generate \
        --library target/release/libradio_core.so \
        --language python \
        --out-dir /build/radio_core_py \
    && cp target/release/libradio_core.so /build/radio_core_py/libradio_core.so \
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
