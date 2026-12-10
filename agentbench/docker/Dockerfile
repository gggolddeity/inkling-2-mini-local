# Sandbox for agent runs: the harness, its shell tools and the task checks all execute in here,
# so a sloppy model can only damage the mounted task workspace.
FROM node:24-bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 git ca-certificates sqlite3 ripgrep curl procps \
 && rm -rf /var/lib/apt/lists/* \
 && ln -sf /usr/bin/python3 /usr/local/bin/python

# DeepSeek Harness is a fast-moving developer preview: pin the version the benchmark was validated with.
ARG DSH_VERSION=0.2.2-rc.5
RUN npm install -g @deepseek-ai/dsh@${DSH_VERSION} && npm cache clean --force

ENV DSH_HOME=/dsh-home \
    PYTHONDONTWRITEBYTECODE=1 \
    GIT_CONFIG_GLOBAL=/tmp/gitconfig
RUN git config --file /tmp/gitconfig user.email agent@example.com \
 && git config --file /tmp/gitconfig user.name agent \
 && git config --file /tmp/gitconfig --add safe.directory '*' \
 && chmod 666 /tmp/gitconfig && mkdir -p /dsh-home /work && chmod 777 /dsh-home /work

WORKDIR /work
