import * as NetAddress from "effect/net/NetAddress";

export function nativeAdmissionForListener(address: NetAddress.SocketAddress): string | undefined {
  if (!NetAddress.isInetAddress(address) || !address.port) return undefined;
  // A wildcard IPv6-only listener has no IPv4 socket.
  const host = NetAddress.isUnspecified(address.address)
    ? (NetAddress.isIpv6Address(address.address) ? "[::1]" : "127.0.0.1")
    : NetAddress.formatUrlHostString(NetAddress.formatIp(address.address));
  return ["127.0.0.1","[::1]"].includes(host) ? `http://${host}:${address.port}/api/sobol/v1/admit` : undefined;
}
