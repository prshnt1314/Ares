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
  await expect(page.locator(".cards h3")).toHaveCount(50);
  await expect(page.locator(".cards h3").first()).toHaveText("Goa");
  const bali = page.locator(".cards article").filter({ hasText: "Bali" });
  await expect(page.getByText(/Lowest cached fare on any date: ₹18,500 for one adult/)).toBeVisible();

  await expect(bali.getByText("Visa on arrival", { exact: true })).toBeVisible();

  await bali.getByRole("button", { name: "View fare calendar" }).click();
  await expect(page.getByText("OBSERVED FARE CALENDAR")).toBeVisible();
  await expect(page.getByText(/1 of \d+ days have stored fares/)).toBeVisible();

  const observedDay = page.getByRole("button", { name: /₹18,500/ });
  await expect(observedDay).toBeVisible();
  await observedDay.click();
  await expect(page.getByText(/OBSERVED RETURN FARE/)).toBeVisible();
  await expect(page.locator(".calendar-detail").getByText("₹18,500")).toBeVisible();
  expect(apiFailures).toEqual([]);
});

test("Discover shows the live fare, visa answer, score and known cost for the chosen dates", async ({ page }) => {
  await page.goto("/");
  const card = page.locator(".cards article").filter({ hasText: "Bali" });
  await expect(card.getByText("₹81,200", { exact: true })).toBeVisible();
  await expect(card.getByText(/whole party of 4, round trip · 2 hours old/)).toBeVisible();
  await expect(card.getByText("Visa on arrival", { exact: true })).toBeVisible();
  await expect(card.getByText(/^Score \d+$/)).toBeVisible();
  await expect(card.getByText(/hotels not included/).first()).toBeVisible();
  await expect(page.getByRole("button", { name: /Resync live fares/ })).toHaveCount(0);
});

test("Discover estimates fares for a month without exact dates", async ({ page }) => {
  await page.goto("/");
  const card = page.locator(".cards article").filter({ hasText: "Bali" });
  await expect(card.getByText(/Usual fare in .*about ₹84,000 for 4 travellers/)).toBeVisible();
  await page.getByLabel("Travellers").selectOption("2");
  await expect(card.getByText(/about ₹42,000 for 2 travellers/)).toBeVisible();
  await page.getByLabel("Sort by").selectOption("usual");
  await expect(page.locator(".cards h3").first()).toHaveText("Bali");
  await card.getByRole("button", { name: "Best months" }).click();
  await expect(card.getByRole("cell", { name: "₹21,000" })).toBeVisible();
});

test("Destinations follow the month filter and the admin section comes last", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator(".cards h3")).toHaveCount(50);
  await expect(page.locator(".main > section h2")).toHaveText(
    ["Usual fares by month", "Destination opportunities", "Fare data on this page", "Resync"]);
});

test("The trip planner is hidden", async ({ page }) => {
  await page.goto("/legacy");
  await expect(page).toHaveURL("http://127.0.0.1:3000/");
  await expect(page.getByRole("heading", { name: "Where can you go?" })).toBeVisible();
  await expect(page.getByText(/Plan a trip|trip ID/i)).toHaveCount(0);
});
