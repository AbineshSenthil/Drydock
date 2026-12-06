import test from "node:test";
import assert from "node:assert/strict";
import { z } from "../index.ts";

test("[REQ-02] accepts valid lowercase kebab-case slugs", () => {
  const schema = (z.string() as any).slug();
  assert.equal(schema.parse("hello-world"), "hello-world");
  assert.equal(schema.parse("click-8-5-1"), "click-8-5-1");
  assert.equal(schema.parse("a"), "a");
  assert.equal(schema.parse("v2"), "v2");
});

test("[REQ-02] [REQ-03] rejects uppercase, spaces, underscores, leading/trailing/double hyphens", () => {
  const schema = (z.string() as any).slug("must be a valid slug");
  for (const bad of ["", "Hello-World", "hello_world", "-leading", "trailing-", "double--dash", "has space"]) {
    const res = schema.safeParse(bad);
    assert.equal(res.success, false, `Expected failure for ${bad}`);
    if (!res.success) {
      assert.equal(res.error.issues[0].code, "invalid_string");
      assert.equal((res.error.issues[0] as any).validation, "slug");
      assert.equal(res.error.issues[0].message, "must be a valid slug");
    }
  }
});

test("[REQ-04] exposes isSlug getter", () => {
  assert.equal((z.string() as any).isSlug, false);
  assert.equal(((z.string() as any).slug() as any).isSlug, true);
});

test("[REQ-05] composes cleanly with trim/toLowerCase and preserves existing checks", () => {
  const schema = (z.string().trim().toLowerCase() as any).slug();
  assert.equal(schema.parse("  My-Post-2026  "), "my-post-2026");
  assert.equal(z.string().email().safeParse("dev@example.com").success, true);
  assert.equal(z.string().url().safeParse("https://example.com").success, true);
});
