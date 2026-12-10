# MikroTik (RouterOS 7): WireGuard access to the Inkling API on one PC and to nothing else.
# Replace <PC_IP> (LAN address of the PC running llama-server), <CLIENT_PUBLIC_KEY> and the interface
# name in step 5, then paste line by line into the router terminal. WireGuard subnet: 10.77.0.0/24.

# 1. Pin the PC address so it never changes
/ip dhcp-server lease make-static [find address=<PC_IP>]

# 2. WireGuard interface and one peer (the external harness)
/interface wireguard add name=wg-llm listen-port=51820
/ip address add address=10.77.0.1/24 interface=wg-llm
/interface wireguard peers add interface=wg-llm public-key="<CLIENT_PUBLIC_KEY>" allowed-address=10.77.0.2/32 comment="llm harness"

# 3. Let the tunnel in from the internet (move this rule ABOVE the "drop all not coming from LAN" rule)
/ip firewall filter add chain=input action=accept protocol=udp dst-port=51820 comment="wg-llm: handshake"

# 4. The tunnel may reach only PC:8090 - not the router, not the rest of the LAN, not the internet
/ip firewall filter add chain=forward action=accept in-interface=wg-llm dst-address=<PC_IP> protocol=tcp dst-port=8090 comment="wg-llm: API only"
/ip firewall filter add chain=forward action=drop in-interface=wg-llm comment="wg-llm: drop everything else"
/ip firewall filter add chain=input action=drop in-interface=wg-llm comment="wg-llm: no access to the router itself"
# (place the three rules above before any generic "accept" rules of the same chain; the default
#  "accept established,related" rule may stay first)

# 5. The PC sees the router's LAN address as the source, so its replies stay in the LAN
#    (the PC runs a VPN client with its own default route). Adjust the interface name if yours is not "bridge".
/ip firewall nat add chain=srcnat action=masquerade src-address=10.77.0.0/24 dst-address=<PC_IP> out-interface=bridge comment="wg-llm: hide behind router LAN address"

# 6. What you need for the client config
/interface wireguard print        # public-key of the router
/ip cloud set ddns-enabled=yes
/ip cloud print                   # dns-name (endpoint) and a warning if the router is behind NAT

# ---- client side (wg0.conf on the machine that runs the harness) ----
# [Interface]
# PrivateKey = <CLIENT_PRIVATE_KEY>
# Address = 10.77.0.2/32
#
# [Peer]
# PublicKey = <ROUTER_PUBLIC_KEY>
# Endpoint = <dns-name from /ip cloud print>:51820
# AllowedIPs = <PC_IP>/32
# PersistentKeepalive = 25
#
# Harness settings:  base URL http://<PC_IP>:8090/v1 , API key = contents of api_key.txt on the PC
