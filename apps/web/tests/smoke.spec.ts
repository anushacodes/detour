import { expect, test } from "@playwright/test";

test.describe("Trip club fixture shell smoke", () => {
  test("renders labelled Trip club shell without fake navigation or horizontal overflow", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/");

    await expect(page.getByTestId("fixture-shell-banner")).toContainText(
      "Trip club · Fixture-only shell",
    );
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(
      "A little time in Porto.",
    );

    // Ensure no fake working navigation landmarks, links, or unimplemented interactive buttons exist.
    await expect(page.locator("nav")).toHaveCount(0);
    await expect(page.locator("a[href]")).toHaveCount(0);
    await expect(page.locator("button")).toHaveCount(0);

    for (const viewport of [
      { width: 1440, height: 900 },
      { width: 375, height: 812 },
    ]) {
      await test.step(`readable content at ${viewport.width}px`, async () => {
        await page.setViewportSize(viewport);
        await page.evaluate(() => document.fonts.ready);

        const clippedText = await page.evaluate(() => {
          const viewportWidth = document.documentElement.clientWidth;
          const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          const clipped: { text: string; left: number; right: number }[] = [];
          let node = walker.nextNode();

          // Text ranges expose clipped glyphs even when body hides horizontal overflow.
          while (node) {
            const text = node.textContent?.trim();
            if (text) {
              const range = document.createRange();
              range.selectNodeContents(node);
              for (const rect of range.getClientRects()) {
                if (rect.left < -1 || rect.right > viewportWidth + 1) {
                  clipped.push({ text: text.slice(0, 80), left: rect.left, right: rect.right });
                }
              }
            }
            node = walker.nextNode();
          }
          return clipped;
        });

        expect(clippedText, "Fixture text must remain inside the viewport").toEqual([]);
        const documentOverflows = await page.evaluate(
          () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
        );
        expect(documentOverflows).toBe(false);
      });
    }
  });
});
