#!/bin/sh
# usage: ovpn-test.sh CONFIG URL [AUTH_HEADER]
# Optional files next to CONFIG: auth.txt (username, password), proxy.txt ("host port" of an HTTP proxy).
# Brings the tunnel up, checks that URL's host is routed through it, requests URL and tears everything down.
CFG="$1"; URL="$2"; AUTH="$3"
DIR=$(dirname "$CFG")
EXTRA=""
[ -f "$DIR/auth.txt" ] && EXTRA="$EXTRA --auth-user-pass $DIR/auth.txt"
[ -f "$DIR/proxy.txt" ] && EXTRA="$EXTRA --http-proxy $(cat "$DIR/proxy.txt")"
# shellcheck disable=SC2086
openvpn --config "$CFG" $EXTRA --connect-retry-max 2 --log /tmp/ovpn.log --daemon --writepid /tmp/ovpn.pid
UP=no
for i in $(seq 1 45); do
  if grep -q "Initialization Sequence Completed" /tmp/ovpn.log 2>/dev/null; then UP=yes; break; fi
  grep -q -E "AUTH_FAILED|Exiting due to fatal error" /tmp/ovpn.log 2>/dev/null && break
  sleep 1
done
echo "=== openvpn log (last lines) ==="; grep -v -i "password" /tmp/ovpn.log | cut -c26- | tail -n 12
HOST=$(echo "$URL" | sed -E 's#https?://([^:/]+).*#\1#')
echo "=== route to $HOST ==="; ip -4 route get "$HOST"
if [ "$UP" != yes ]; then
  echo
  echo "RESULT: FAIL - the tunnel did not come up (wrong password, user disabled on the router, or no connection)."
  kill "$(cat /tmp/ovpn.pid 2>/dev/null)" 2>/dev/null; exit 1
fi
if ! ip -4 route get "$HOST" | grep -q " dev tun"; then
  echo; echo "RESULT: FAIL - the tunnel is up but $HOST is not routed through it."
  kill "$(cat /tmp/ovpn.pid)" 2>/dev/null; exit 1
fi
echo "=== request through the tunnel ==="
if [ -n "$AUTH" ]; then CODE=$(curl -s -m 30 -o /tmp/body -w "%{http_code}" -H "$AUTH" "$URL"); else CODE=$(curl -s -m 30 -o /tmp/body -w "%{http_code}" "$URL"); fi
echo "http $CODE"; head -c 200 /tmp/body; echo
echo "=== a public address still goes outside the tunnel ==="; ip -4 route get 1.1.1.1
kill "$(cat /tmp/ovpn.pid)" 2>/dev/null
echo
if [ "$CODE" = 200 ]; then echo "RESULT: OK - the model answered through the VPN tunnel."; else echo "RESULT: FAIL - tunnel up, but the model answered http $CODE."; exit 1; fi
