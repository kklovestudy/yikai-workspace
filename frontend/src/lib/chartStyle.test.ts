import { expect, it } from "vitest";
import { fade } from "./chartStyle";

it("六位色值加透明度，认不出的原样返回", () => {
  expect(fade("#4f9ae0", 0.18)).toBe("rgba(79,154,224,0.18)");
  expect(fade("rgba(0,0,0,0.1)", 0.5)).toBe("rgba(0,0,0,0.1)");
});
