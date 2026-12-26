import { expect, it } from "vitest";
import { fade } from "./chartStyle";

it("六位色值加透明度，认不出的原样返回", () => {
  expect(fade("#4f9ae0", 0.18)).toBe("rgba(79,154,224,0.18)");
  expect(fade("rgba(0,0,0,0.1)", 0.5)).toBe("rgba(0,0,0,0.1)");
});

it("打包时被缩写成三位的色值也要能加透明度", () => {
  // 打包压缩会把 #0066cc 写成 #06c；认不出就会把走势图底色涂成实心
  expect(fade("#06c", 0.18)).toBe("rgba(0,102,204,0.18)");
});
