import { test, expect } from "@playwright/test";
import { clearGuestData, readGuestWorkouts } from "./utils/storage";
import { openWorkoutForm, renameWorkout } from "./utils/workouts";

// Helper function to dismiss common overlays that might interfere with clicks
async function dismissOverlays(page: any) {
  // Try to dismiss cookie consent banners
  try {
    const cookieButtons = page.locator(
      'button:has-text("Accept"), button:has-text("Got it"), button:has-text("OK"), [data-testid*="cookie"], [data-testid*="consent"]',
    );
    const cookieButton = await cookieButtons.first();
    if (await cookieButton.isVisible()) {
      await cookieButton.click();
      await page.waitForTimeout(1000); // Wait for animation
    }
  } catch (error) {
    // Ignore if no cookie banner found
  }

  // Try to dismiss chat widgets or other overlays
  try {
    const overlayButtons = page.locator(
      'button[aria-label*="close"], button[aria-label*="dismiss"], .close-button, .dismiss-button',
    );
    const overlayButton = await overlayButtons.first();
    if (await overlayButton.isVisible()) {
      await overlayButton.click();
      await page.waitForTimeout(1000); // Wait for animation
    }
  } catch (error) {
    // Ignore if no overlay found
  }
}

test.describe("Guest Mode Workout Creation", () => {
  test.beforeEach(async ({ page }) => {
    await clearGuestData(page);
  });

  test("should persist a guest workout through resume, delete and reload", async ({ page }) => {
    // Enhanced error logging to catch React loading issues
    const jsErrors: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") {
        console.log(`BROWSER ERROR: ${msg.text()}`);
        jsErrors.push(msg.text());
      } else {
        console.log(`BROWSER LOG: ${msg.text()}`);
      }
    });
    page.on("pageerror", (error) => {
      console.log(`PAGE ERROR: ${error.message}`);
      console.log(`PAGE ERROR STACK: ${error.stack}`);
      jsErrors.push(`PAGE ERROR: ${error.message}`);
    });
    page.on("requestfailed", (request) => {
      const failure = request.failure();
      if (failure) {
        console.log(
          `REQUEST FAILED: ${request.method()} ${request.url()} - ${failure.errorText}`,
        );
        jsErrors.push(
          `REQUEST FAILED: ${request.url()} - ${failure.errorText}`,
        );
      }
    });
    // Go directly to workouts; '/' redirects there now
    await page.route("**/auth/session", (route) => {
      route.fulfill({
        status: 401,
        body: JSON.stringify({ detail: "Not authenticated" }),
      });
    });

    await page.goto("/workouts", { waitUntil: "domcontentloaded" });

    // Verify we are on workouts page
    await expect(page).toHaveURL(/\/workouts$/, { timeout: 10000 });
    await expect(page.getByRole("heading", {
      name: "Workouts",
      exact: true,
    })).toBeVisible();

    // Dismiss any overlays that might interfere with primary actions
    await dismissOverlays(page);

    // 2. Use the floating action button to show the workout form
    await openWorkoutForm(page);

    // 4. Fill out the workout form
    const workoutName = `Test Workout ${Date.now()}`;
    await renameWorkout(page, workoutName);

    await page.getByTestId("workout-notes-input").fill("E2E test notes");

    // 5. Open workout type modal and select a type
    await page.getByTestId("open-workout-type-modal").click();
    await expect(
      page
        .locator('div[role="dialog"], .fixed')
        .filter({ hasText: "Select Workout Type" }),
    ).toBeVisible();
    await page.getByTestId("workout-type-strength-training").click();

    // 6. Submit the form
    await page.getByTestId("start-workout-button").click();

    // 7. Verify the app navigates to the new workout's page
    await expect(page).toHaveURL(new RegExp("/workouts/.+"), {
      timeout: 10000,
    });
    await expect(page.locator(`h2:has-text("${workoutName}")`)).toBeVisible();

    // 8. Create a custom exercise: it is added once, without reselecting it
    const exerciseName = `Guest Exercise ${Date.now()}`;
    const exerciseRow = page.locator("h3").filter({ hasText: exerciseName });
    await page.getByRole("button", { name: "Add Exercise" }).click();
    await page.getByPlaceholder(/search exercise types/i).fill(exerciseName);
    await page.getByRole("button", { name: /create/i }).first().click();
    await expect(exerciseRow).toHaveCount(1);

    const workoutUrl = page.url();
    const workoutId = new URL(workoutUrl).pathname.split("/").pop();
    // Reload only after the write lands, so the checks below test persistence.
    const expectPersisted = (active: boolean, exercises: string[]) =>
      expect
        .poll(async () => {
          const workout = (await readGuestWorkouts(page)).find(
            ({ id }) => id === workoutId,
          );
          return (
            workout && {
              active: workout.end_time === null,
              exercises: workout.exercises.map(
                ({ exercise_type }) => exercise_type.name,
              ),
            }
          );
        })
        .toEqual({ active, exercises });

    // 9. Finish, then resume from the finished workout
    const finishButton = page.getByRole("button", {
      name: "Floating action button",
      exact: true,
    });
    const resumeButton = page.getByRole("button", { name: "Resume Workout" });
    await finishButton.click();
    await page
      .getByRole("button", { name: "Finish Workout", exact: true })
      .last()
      .click();
    await expect(page).toHaveURL(/\/workouts$/);
    await expectPersisted(false, [exerciseName]);
    await page.goto(workoutUrl);
    await resumeButton.click();
    await expect(resumeButton).toHaveCount(0);
    await expectPersisted(true, [exerciseName]);

    // 10. Still active, with its exercise, after a reload
    await page.reload();
    await expect(exerciseRow).toHaveCount(1);
    await expect(finishButton).toBeVisible();
    await expect(resumeButton).toHaveCount(0);

    // 11. A deleted exercise stays gone after a reload
    await page
      .getByRole("button", { name: /^(Show|Hide) details$/ })
      .locator('button[aria-haspopup="dialog"]')
      .click();
    await page.getByRole("button", { name: "Delete Exercise" }).click();
    await page
      .getByRole("alertdialog")
      .getByRole("button", { name: "Delete Exercise" })
      .click();
    await expect(exerciseRow).toHaveCount(0);
    await expectPersisted(true, []);
    await page.reload();
    await expect(page.locator(`h2:has-text("${workoutName}")`)).toBeVisible();
    await expect(finishButton).toBeVisible();
    await expect(exerciseRow).toHaveCount(0);
  });

  // Playwright disposes this test's isolated context, including its storage.
});
