import { cleanup, render, screen, within } from "@testing-library/preact";
import { afterEach, expect, test } from "vitest";
import { MeContext, type Me } from "../me";
import { HowItWorks } from "./HowItWorks";

const ME: Me = {
  id: 1,
  email: "a@b.co",
  is_admin: false,
  status: "approved",
  residence_country: "BD",
  timezone: null,
  min_yoe: null,
  focus: "both",
  citizenships: ["BD"],
  next_run_at: null,
  last_updated_at: null,
};

function renderAs(me: Me | null) {
  return render(
    <MeContext.Provider value={{ me, refresh: async () => {}, logout: async () => {} }}>
      <HowItWorks />
    </MeContext.Provider>,
  );
}

afterEach(cleanup);

test("explains the cadence, the checking steps, new vs seen, the focus and the sources", () => {
  renderAs(null);
  expect(screen.getByRole("heading", { level: 1, name: "How Lighthouse works" })).toBeInTheDocument();
  const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
  expect(headings).toEqual([
    "When new jobs arrive",
    "How each job is checked",
    "Reading the verdicts",
    "New and seen",
    "Your focus",
    "Sources",
  ]);
  expect(screen.getByText(/One shared run every 48 hours/)).toBeInTheDocument();
  expect(screen.getByText(/An AI model reads the posting/)).toBeInTheDocument();
  expect(screen.getByText(/shown with what's unknown, not hidden/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "GeoNames" })).toHaveAttribute("href", "https://www.geonames.org/");
  expect(screen.getByRole("link", { name: "storesignalhq/ats-job-boards" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "himalayas.app" })).toBeInTheDocument();
});

test("shares the reading column with Settings", () => {
  renderAs(null);
  expect(screen.getByRole("main")).toHaveClass("page", "read");
});

test("the verdict legend uses the verdict colours and the Jobs wording", () => {
  renderAs(null);
  const legend = document.querySelector("dl.legend") as HTMLElement;
  const terms = within(legend).getAllByRole("term");
  expect(terms.map((t) => [t.textContent, t.className])).toEqual([
    ["Visa sponsored", "v-visa"],
    ["Relocation support", "v-reloc"],
    ["Remote · open to your country", "v-remote"],
    ["Remote · worldwide", "v-remote"],
    ["Remote · where not stated", "v-unknown"],
    ["Remote · some countries only", "v-unknown"],
  ]);
});

test("signed in: the legend names where you live and the run status is shown", () => {
  const now = Date.now();
  renderAs({
    ...ME,
    last_updated_at: new Date(now - 14 * 3600000 - 60000).toISOString(),
    next_run_at: new Date(now + 32 * 3600000 + 60000).toISOString(),
  });
  expect(screen.getByText("Remote · open to Bangladesh")).toHaveClass("v-remote");
  expect(screen.getByText("Updated 14h ago · next in 32h.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/settings");
});
