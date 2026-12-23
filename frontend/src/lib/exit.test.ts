import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import { requestExit } from "./exit";

const down = async () => {
  throw new ApiError(0, "连不上");
};
const noWait = async () => {};

describe("退出工作台", () => {
  it.each([403, 500])("接口返回 %i 时后台还在，不能说已退出", async (status) => {
    const error = await requestExit({
      post: async () => {
        throw new ApiError(status, "拒绝");
      },
      ping: down,
      sleep: noWait,
    });
    expect(error).toContain("拒绝");
  });

  it("连不上后端就当已经退出", async () => {
    expect(await requestExit({ post: down, ping: down, sleep: noWait })).toBeNull();
  });

  it("接口受理后等后台真正停掉", async () => {
    let alive = 3;
    const error = await requestExit({
      post: async () => ({ ok: true }),
      ping: async () => {
        if (alive-- <= 0) await down();
      },
      sleep: noWait,
    });
    expect(error).toBeNull();
    expect(alive).toBe(-1);
  });

  it("一直停不下来时提示先别复制数据库", async () => {
    const error = await requestExit({ post: async () => ({ ok: true }), ping: async () => ({}), sleep: noWait });
    expect(error).toContain("不要复制财务数据库");
  });
});
