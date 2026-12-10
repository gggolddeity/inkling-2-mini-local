# Throw-away OpenVPN client for testing a remote-access profile end to end:
#   docker run --rm --cap-add NET_ADMIN --device /dev/net/tun -v <dir>:/cfg ovpn-test /cfg/client.ovpn http://<ip>:8080/health
FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends openvpn curl iproute2 ca-certificates openssl \
 && rm -rf /var/lib/apt/lists/*
COPY ovpn-test.sh /usr/local/bin/ovpn-test.sh
RUN chmod +x /usr/local/bin/ovpn-test.sh
ENTRYPOINT ["/usr/local/bin/ovpn-test.sh"]
