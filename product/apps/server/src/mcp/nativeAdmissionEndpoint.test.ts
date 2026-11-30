import assert from "node:assert/strict";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { test } from "node:test";
import * as NetAddress from "effect/net/NetAddress";
import { nativeAdmissionForListener } from "./nativeAdmissionEndpoint.ts";

test("reach the actual T3 port over its numeric loopback family, including IPv6-only listeners", async () => {
  for (const [host,numeric] of [["127.0.0.1","127.0.0.1"],["0.0.0.0","127.0.0.1"],["::1","[::1]"],["::","[::1]"]]) {
    const server = createServer((request,response) => { response.end(request.url); });
    try {
      await new Promise<void>((resolve,reject) => server.once("error",reject).listen({host,port:0,ipv6Only:true},resolve));
      const actual = server.address() as AddressInfo;
      const endpoint = nativeAdmissionForListener(NetAddress.inetAddressFromIpStringUnsafe(actual.address,actual.port));
      assert.equal(endpoint,`http://${numeric}:${actual.port}/api/sobol/v1/admit`);
      assert.equal(await (await fetch(endpoint!)).text(),"/api/sobol/v1/admit");
    } finally {
      await new Promise<void>(resolve => server.close(() => resolve()));
    }
  }
  assert.equal(nativeAdmissionForListener(NetAddress.inetAddressFromIpStringUnsafe("192.0.2.10",443)),undefined);
  assert.equal(nativeAdmissionForListener(NetAddress.inetAddressFromIpStringUnsafe("127.0.0.1",0)),undefined);
  assert.equal(nativeAdmissionForListener(NetAddress.unixPathAddress("/tmp/socket")),undefined);
});
