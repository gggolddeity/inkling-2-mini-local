# MikroTik RouterOS 6 (no WireGuard there): OpenVPN access to the model on one PC and to nothing else.
# Tested end to end on RB951Ui-2HnD, RouterOS 6.49.13, with OpenVPN 2.4, 2.5 and 2.6 clients. Paste into System > Scripts as two scripts
# (step 1 generates 2048-bit keys and takes a minute on old routers), then run them in order.
# Replace: <PC_IP> (the PC running llama-server), <WAN_IF> (the internet interface, e.g. ether1),
# <LAN_IF> (the LAN bridge, e.g. bridge1), 8090 if your server uses another port.
# The VPN user is created DISABLED and without a password: set the password yourself in
# PPP > Secrets, then enable it. Clients then authenticate with login + password and verify the server
# certificate against the CA exported in step 2.

# ---------------- step 1: local CA and server certificate ----------------
:if ([:len [/certificate find name="inkling-ca"]] = 0) do={
  /certificate add name=inkling-ca common-name=inkling-ca key-size=2048 days-valid=3650 key-usage=key-cert-sign,crl-sign
  /certificate sign inkling-ca
}
:if ([:len [/certificate find name="inkling-server"]] = 0) do={
  /certificate add name=inkling-server common-name=inkling-server key-size=2048 days-valid=3650 key-usage=digital-signature,key-encipherment,tls-server
  /certificate sign inkling-server ca=inkling-ca
}

# ---------------- step 2: server, user, firewall, NAT ----------------
:local pcip "<PC_IP>"
:local vpnnet "10.77.0.0/24"
:if ([:len [/ip pool find name="inkling-vpn-pool"]] = 0) do={ /ip pool add name=inkling-vpn-pool ranges=10.77.0.10-10.77.0.50 }
:if ([:len [/ppp profile find name="inkling-vpn"]] = 0) do={
  /ppp profile add name=inkling-vpn local-address=10.77.0.1 remote-address=inkling-vpn-pool change-tcp-mss=yes only-one=yes
}
:if ([:len [/ppp secret find name="client1"]] = 0) do={
  /ppp secret add name=client1 service=ovpn profile=inkling-vpn remote-address=10.77.0.2 disabled=yes comment="inkling-vpn: set a password, then enable"
}
# leave use-encryption at its default: "required" demands MPPE, which OpenVPN never negotiates, and RouterOS
# then drops every client right after the TLS handshake without logging a reason
# RouterOS 6 speaks OpenVPN over TCP only, with AES-CBC and SHA1 HMAC
/interface ovpn-server server set enabled=yes port=1194 mode=ip netmask=24 default-profile=inkling-vpn certificate=inkling-server require-client-certificate=no auth=sha1 cipher=aes256 keepalive-timeout=60

# accept OpenVPN from the internet: placed just before the last rule of the input chain (normally "drop all")
:if ([:len [/ip firewall filter find comment="inkling-vpn: OpenVPN in"]] = 0) do={
  :local inp [/ip firewall filter find chain=input]
  /ip firewall filter add chain=input action=accept protocol=tcp dst-port=1194 in-interface=<WAN_IF> comment="inkling-vpn: OpenVPN in" place-before=[:pick $inp ([:len $inp] - 1)]
}
# the tunnel may open connections to <PC_IP>:8090 only; nothing may open connections into the tunnel
:if ([:len [/ip firewall filter find comment="inkling-vpn: model only"]] = 0) do={
  /ip firewall filter add chain=forward action=accept src-address=$vpnnet dst-address=$pcip protocol=tcp dst-port=8090 comment="inkling-vpn: model only"
  /ip firewall filter add chain=forward action=drop src-address=$vpnnet connection-state=new comment="inkling-vpn: nothing else from the tunnel"
  /ip firewall filter add chain=forward action=drop dst-address=$vpnnet connection-state=new comment="inkling-vpn: nothing into the tunnel"
}
# keep model traffic away from any dst-nat rule that matches the same port without a destination address
:if ([:len [/ip firewall nat find comment="inkling-vpn: keep model traffic out of other dst-nat"]] = 0) do={
  :local dn [/ip firewall nat find chain=dstnat]
  :if ([:len $dn] > 0) do={
    /ip firewall nat add chain=dstnat action=accept src-address=$vpnnet dst-address=$pcip protocol=tcp dst-port=8090 comment="inkling-vpn: keep model traffic out of other dst-nat" place-before=[:pick $dn 0]
  }
}
# the PC sees the router as the source, so its replies stay in the LAN even if the PC runs its own VPN
:if ([:len [/ip firewall nat find comment="inkling-vpn: PC replies to the router"]] = 0) do={
  /ip firewall nat add chain=srcnat action=masquerade src-address=$vpnnet dst-address=$pcip out-interface=<LAN_IF> comment="inkling-vpn: PC replies to the router"
}
# pin the PC address and get a stable DNS name for a dynamic public IP
:local l [/ip dhcp-server lease find address=$pcip]
:if ([:len $l] > 0) do={ :if ([/ip dhcp-server lease get [:pick $l 0] dynamic]) do={ /ip dhcp-server lease make-static [:pick $l 0] } }
/ip cloud set ddns-enabled=yes
# export the CA certificate (public) and show it as a script source, so it can be copied from WebFig
/certificate export-certificate inkling-ca type=pem
:delay 2s
:if ([:len [/system script find name="inkling-out-ca"]] > 0) do={ /system script remove [/system script find name="inkling-out-ca"] }
/system script add name=inkling-out-ca source=[/file get [/file find name="cert_export_inkling-ca.crt"] contents]

# ---------------- client profile (.ovpn) ----------------
# client
# dev tun
# proto tcp-client
# remote <DDNS name from /ip cloud print> 1194
# nobind
# persist-key
# persist-tun
# remote-cert-tls server
# verify-x509-name inkling-server name
# auth-user-pass
# auth SHA1
# data-ciphers AES-256-CBC
# data-ciphers-fallback AES-256-CBC
# ignore-unknown-option disable-dco
# disable-dco
# route-nopull                              <- take no routes or DNS from the server
# route <PC_IP> 255.255.255.255             <- only the model goes through the tunnel
# <ca>
# (contents of the inkling-out-ca script)
# </ca>
