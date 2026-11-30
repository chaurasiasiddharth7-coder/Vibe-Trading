# TradingAgents (Tauric Research, Apache-2.0) as a small private service for the desk: one question in,
# one verdict out. Reachable only on the desk's Docker network; it researches, it never trades.
FROM node:22-slim
ARG TA_VERSION=1.0.1
RUN npm i -g --omit=dev "@tauric/tradingagents@${TA_VERSION}" && npm cache clean --force \
 && useradd -m -u 10001 ta
COPY server.mjs /srv/server.mjs
USER ta
ENV TRADINGAGENTS_HOME=/home/ta/.tauric \
    PORT=8790
EXPOSE 8790
CMD ["node", "/srv/server.mjs"]
