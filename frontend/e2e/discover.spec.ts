import { expect, test } from "@playwright/test";

test.use({ timezoneId: "Asia/Kolkata" });

test("Discover renders backend data and opens an observed fare calendar", async ({ page }) => {
  const apiFailures: string[] = [];
  page.on("response", response => {
    if (response.url().includes(":8000/api/") && response.status() >= 400) {
      apiFailures.push(`${response.status()} ${response.url()}`);
    }
  });

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Where can you go?" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Bali" })).toBeVisible();
  await expect(page.getByText("₹18,500", { exact: true }).first()).toBeVisible();

  await expect(page.getByText("Visa on arrival", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "View fare calendar" }).click();
  await expect(page.getByText("OBSERVED FARE CALENDAR")).toBeVisible();
  await expect(page.getByText(/1 of \d+ days have stored fares/)).toBeVisible();

  const observedDay = page.getByRole("button", { name: /₹18,500/ });
  await expect(observedDay).toBeVisible();
  await observedDay.click();
  await expect(page.getByText(/OBSERVED RETURN FARE/)).toBeVisible();
  await expect(page.locator(".calendar-detail").getByText("₹18,500")).toBeVisible();
  expect(apiFailures).toEqual([]);
});

test("A trip shows its live fare, score and known cost on the destination card", async ({ page }) => {
  await page.goto("/legacy");
  await page.getByLabel("Existing trip ID").fill("trip_e2e");
  await page.getByRole("button", { name: "Load trip data" }).click();
  await page.getByRole("tab", { name: /International/ }).click();

  const card = page.locator(".cards article").filter({ hasText: "Bali" });
  await expect(card.getByText("₹81,200", { exact: true })).toBeVisible();
  await expect(card.getByText(/whole party of 4, round trip · 2 hours old/)).toBeVisible();
  await expect(card.getByText("Visa on arrival", { exact: true })).toBeVisible();
  await expect(card.getByText(/^Score \d+$/)).toBeVisible();
  await expect(card.getByText(/hotels not included/).first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Resync live fares" })).toHaveCount(0);
  await expect(page.getByText(/Trending|Hotel tier|Home airport/)).toHaveCount(0);
});
