import { expect, test } from "@playwright/test";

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
