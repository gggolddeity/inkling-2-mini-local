#!/bin/sh
# usage: ovpn-test.sh CONFIG URL [AUTH_HEADER]
# Optional files next to CONFIG: auth.txt (username, password), proxy.txt ("host port" of an HTTP proxy).
# Brings the tunnel up, shows the routes, requests URL through it and tears everything down.
CFG="$1"; URL="$2"; AUTH="$3"
DIR=$(dirname "$CFG")
EXTRA=""
[ -f "$DIR/auth.txt" ] && EXTRA="$EXTRA --auth-user-pass $DIR/auth.txt"
[ -f "$DIR/proxy.txt" ] && EXTRA="$EXTRA --http-proxy $(cat "$DIR/proxy.txt")"
# shellcheck disable=SC2086
openvpn --config "$CFG" $EXTRA --log /tmp/ovpn.log --daemon --writepid /tmp/ovpn.pid
for i in $(seq 1 45); do
  grep -q "Initialization Sequence Completed" /tmp/ovpn.log 2>/dev/null && break
  grep -q -E "AUTH_FAILED|TLS Error|Exiting due to fatal error|Connection refused" /tmp/ovpn.log 2>/dev/null && break
  sleep 1
done
echo "=== openvpn log ==="; grep -v -i "password" /tmp/ovpn.log | tail -n 30
echo "=== routes ==="; ip -4 route
HOST=$(echo "$URL" | sed -E 's#https?://([^:/]+).*#\1#')
echo "=== route to $HOST ==="; ip -4 route get "$HOST"
echo "=== request through the tunnel ==="
if [ -n "$AUTH" ]; then curl -s -m 20 -o /tmp/body -w "http %{http_code}\n" -H "$AUTH" "$URL"; else curl -s -m 20 -o /tmp/body -w "http %{http_code}\n" "$URL"; fi
head -c 300 /tmp/body; echo
echo "=== a public address still goes outside the tunnel ==="
ip -4 route get 1.1.1.1
kill "$(cat /tmp/ovpn.pid)" 2>/dev/null
