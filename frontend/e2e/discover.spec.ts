import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

const places: { segment: string }[] = JSON.parse(readFileSync("../data/destinations/curated_fallback_v1.json", "utf-8")).destinations;
const india = places.filter((place) => place.segment === "domestic").length;
const abroad = places.length - india;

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
  await expect(page.locator(".cards h3")).toHaveCount(places.length);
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
  await expect(page.locator(".cards h3").first()).toHaveText("Bali, Indonesia");
  await card.getByRole("button", { name: "Best months" }).click();
  await expect(card.getByRole("cell", { name: "₹21,000" })).toBeVisible();
});

test("Destinations follow the month filter and the admin section comes last", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator(".cards h3")).toHaveCount(places.length);
  await expect(page.locator(".main > section h2")).toHaveText(
    ["Usual fares by month", "Destination opportunities", "Fare data on this page", "Resync"]);
});

test("India and abroad can be shown apart, and Indian places carry no visa line", async ({ page }) => {
  await page.goto("/");
  const cards = page.locator(".cards article");
  await page.getByRole("button", { name: "India " + india }).click();
  await expect(cards).toHaveCount(india);
  await expect(cards.locator(".visa-answer")).toHaveCount(0);
  await page.getByRole("button", { name: "Abroad " + abroad }).click();
  await expect(cards).toHaveCount(abroad);
  await expect(cards.first().locator("h3")).toHaveText("Dubai, United Arab Emirates");
  await expect(page.getByRole("heading", { name: "Istanbul, Turkey" })).toBeVisible();
  await page.getByRole("button", { name: "All " + places.length }).click();
  await expect(cards).toHaveCount(places.length);
});

test("A place guide shows ratings, warnings and prices, and cards open Google Flights", async ({ page }) => {
  await page.goto("/");
  const card = page.locator(".cards article").filter({ has: page.getByRole("heading", { name: "Bangkok, Thailand" }) });
  await expect(card.getByRole("link", { name: /Google Flights/ })).toHaveAttribute("href", /google\.com\/travel\/flights.*BKK/);
  await card.getByRole("button", { name: "Place guide" }).click();
  const popup = page.getByRole("dialog", { name: "Place guide: Bangkok, Thailand" });
  await expect(popup.getByText("Stroller", { exact: true })).toBeVisible();
  await expect(popup.getByText(/Cabs that refuse the meter/)).toBeVisible();
  await expect(popup.getByRole("row", { name: /Bottle of water/ })).toBeVisible();
  await popup.getByRole("button", { name: "Close place guide" }).click();
  await expect(popup).toHaveCount(0);
  await card.getByRole("button", { name: "Bangkok, Thailand" }).click();
  await expect(popup).toBeVisible();
  await page.goBack();
  await expect(popup).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Where can you go?" })).toBeVisible();
  await card.getByRole("button", { name: "Place guide" }).click();
  await expect(popup).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(popup).toHaveCount(0);
  await page.locator(".cards article").filter({ has: page.getByRole("heading", { name: "Goa", exact: true }) }).getByRole("button", { name: "Place guide" }).click();
  const goa = page.getByRole("dialog", { name: /Place guide: Goa/ });
  await expect(goa.getByRole("row", { name: /Bottle of water/ })).toContainText("₹29");
  await expect(goa.getByText("INR")).toHaveCount(0);
});

test("The trip planner is hidden", async ({ page }) => {
  await page.goto("/legacy");
  await expect(page).toHaveURL("http://127.0.0.1:3000/");
  await expect(page.getByRole("heading", { name: "Where can you go?" })).toBeVisible();
  await expect(page.getByText(/Plan a trip|trip ID/i)).toHaveCount(0);
});

test("A sleeping server shows a spinner until the places load", async ({ page }) => {
  let asleep = true;
  // Render's answers for a sleeping server carry no CORS headers, so the browser reports a failed fetch.
  await page.route(/:8000\//, route => asleep ? route.abort() : route.continue());
  await page.goto("/");
  await expect(page.locator(".empty .spinner")).toBeVisible();
  await expect(page.getByText(/Waking up the server/)).toBeVisible();
  await expect(page.getByText(/Failed to fetch/)).toHaveCount(0);

  asleep = false;
  await expect(page.locator(".cards h3")).toHaveCount(places.length, { timeout: 15_000 });
  await expect(page.locator(".spinner")).toHaveCount(0);
  await expect(page.locator(".message.error")).toHaveCount(0);
});
