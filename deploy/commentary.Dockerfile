# Build with an isolated context containing only the official b13721 Ubuntu x64
# CPU archive as llama.tar.gz. Mount the model read-only at runtime.
FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && apt-get clean
WORKDIR /opt/llama
RUN --mount=type=bind,source=llama.tar.gz,target=/tmp/llama.tar.gz \
    echo "c88b424a2f51751706c078811b5927c11c2d7d22b720678470d06caf86cad8ac  /tmp/llama.tar.gz" | sha256sum -c - && \
    tar --strip-components=1 -xzf /tmp/llama.tar.gz
ENV LD_LIBRARY_PATH=/opt/llama
USER 10001:10001
RUN ./llama-server --version
ENTRYPOINT ["./llama-server","--host","0.0.0.0","--port","8080","--no-webui","--no-mmproj","-ngl","0","-t","1","-tb","1","-np","1","-c","512","-m","/model.gguf"]

