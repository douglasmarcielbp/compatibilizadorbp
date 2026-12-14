# LibreDWG (dwgread) para ler as plantas de fôrma em DWG; o apt do Debian não traz a 0.13.
FROM python:3.12-slim AS libredwg
RUN apt-get update && apt-get install -y --no-install-recommends build-essential curl xz-utils ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /tmp
RUN curl -fsSL -o l.tar.xz https://github.com/LibreDWG/libredwg/releases/download/0.13.3/libredwg-0.13.3.tar.xz \
    && tar xf l.tar.xz && cd libredwg-0.13.3 \
    && ./configure --prefix=/opt/libredwg --disable-bindings --disable-static >/dev/null \
    && make -j"$(nproc)" >/dev/null && make install >/dev/null

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 COMPAT_DADOS=/dados \
    PATH=/opt/libredwg/bin:$PATH LD_LIBRARY_PATH=/opt/libredwg/lib
COPY --from=libredwg /opt/libredwg/bin/dwgread /opt/libredwg/bin/dwgread
COPY --from=libredwg /opt/libredwg/lib /opt/libredwg/lib
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY pipeline ./pipeline
COPY app ./app
COPY web ./web
COPY viewer ./viewer
COPY dados/regras.json ./dados/regras.json
COPY projetos ./projetos
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
