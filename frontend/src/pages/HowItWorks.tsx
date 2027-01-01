import { useEffect } from "preact/hooks";
import { Page } from "../components/Page";
import { countryName } from "../jobs/model";
import { useSession } from "../me";
import { runStatus } from "../time";

const ext = { target: "_blank", rel: "noopener noreferrer" } as const;

/** What Lighthouse does, when jobs arrive, how each job is checked, what the verdict colours mean, and the sources.
 * Public: reachable signed out (from the login page) and from the account menu. */
export function HowItWorks() {
  const { me } = useSession();
  const home = me?.residence_country ? countryName(me.residence_country, true) : null;
  const status = me ? runStatus(me.last_updated_at, me.next_run_at) : [];

  // a link to a section (/how-it-works#verdicts) is followed in-app, so the browser doesn't scroll to it
  useEffect(() => {
    const id = location.hash.slice(1);
    if (id) document.getElementById(id)?.scrollIntoView?.();
  }, []);

  return (
    <Page title="How it works" class="how read">
      <h1>How Lighthouse works</h1>
      <p class="sub">
        Lighthouse finds jobs you can realistically take: on-site jobs abroad with relocation or visa support in the
        places you'd move to, and remote jobs open to the country you live in. It finds and explains them; you apply on
        the employer's own site.
      </p>

      <section aria-labelledby="how-when">
        <h2 id="how-when">When new jobs arrive</h2>
        <p>
          One shared run every 48 hours collects new postings for everyone, and new matches appear in your list when it
          finishes. Changes to your search in Settings apply from the next run.
        </p>
        {status.length > 0 && <p class="how-status num">{status.join(" · ")}.</p>}
      </section>

      <section aria-labelledby="how-check">
        <h2 id="how-check">How each job is checked</h2>
        <ol class="how-steps">
          <li>
            <b>Collect.</b> Postings come from company job boards and public job sites (listed under Sources below).
          </li>
          <li>
            <b>Cheap filters first.</b> A posting goes on only if its title matches one of your job titles (or a common
            variation), and it mentions relocation or visa support, or remote work. Postings plainly in places that
            can't fit you are dropped; when in doubt, they're kept.
          </li>
          <li>
            <b>An AI model reads the posting.</b> It notes whether the job offers relocation support or visa
            sponsorship, whether it can be done remotely and from where, and any work permit it asks for.
          </li>
          <li>
            <b>Matched to you.</b> Those answers are checked against your citizenship, where you live and the places
            you'd move to. When the posting doesn't say, the job is shown with what's unknown, not hidden.
          </li>
        </ol>
      </section>

      <section aria-labelledby="how-verdicts" id="verdicts">
        <h2 id="how-verdicts">Reading the verdicts</h2>
        <p>Every job carries one verdict. Colour means the verdict and nothing else.</p>
        <dl class="legend">
          <div>
            <dt class="v-visa">Visa sponsored</dt>
            <dd>The posting says the employer sponsors work visas, for a job in a place you'd move to.</dd>
          </div>
          <div>
            <dt class="v-reloc">Relocation support</dt>
            <dd>
              The employer helps you move, for a job in a place you'd move to. The posting doesn't promise visa
              sponsorship.
            </dd>
          </div>
          <div>
            <dt class="v-remote">Remote · open to {home ?? "your country"}</dt>
            <dd>
              Remote, and the posting allows working from where you live. Long lists read as a count, such as “Remote ·
              42 countries incl. {home ?? "Bangladesh"}”.
            </dd>
          </div>
          <div>
            <dt class="v-remote">Remote · worldwide</dt>
            <dd>Remote from anywhere in the world.</dd>
          </div>
          <div>
            <dt class="v-unknown">Remote · where not stated</dt>
            <dd>
              Remote, but the posting doesn't say where you can work from. Shown so you don't miss it; check before you
              apply.
            </dd>
          </div>
          <div>
            <dt class="v-unknown">Remote · some countries only</dt>
            <dd>Open to some countries only, and Lighthouse doesn't know where you live yet. Add it in Settings.</dd>
          </div>
        </dl>
        <p class="how-note">
          A job's details show the sentence from the posting that the verdict is based on, when there is one.
        </p>
      </section>

      <section aria-labelledby="how-new">
        <h2 id="how-new">New and seen</h2>
        <p>
          A job is new when the latest run found it and you haven't opened it yet. The Jobs page starts with what's new
          since the last run and how many. Opening a posting, or Mark seen, makes a job seen: it stays in your list with
          its title no longer in bold, and Hide seen jobs (under Filters) takes it out of view. Mark all seen clears
          everything new at once.
        </p>
      </section>

      <section aria-labelledby="how-focus">
        <h2 id="how-focus">Your focus</h2>
        <p>
          “What are you looking for?” in {me ? <a href="/settings">Settings</a> : "Settings"} sets where the Jobs page
          opens: Move abroad, Remote from home, or Both. You can switch views on the Jobs page any time.
        </p>
      </section>

      <section aria-labelledby="how-sources">
        <h2 id="how-sources">Sources</h2>
        <p>
          Company job boards on Greenhouse, Ashby and Lever, plus Arbeitnow, Hacker News (“Who is hiring”), We Work
          Remotely and Himalayas for remote roles.
        </p>
        <ul class="how-credits">
          <li>
            Remote jobs data from Himalayas (
            <a href="https://himalayas.app" {...ext}>
              himalayas.app
            </a>
            )
          </li>
          <li>
            Company job-board list from{" "}
            <a href="https://github.com/storesignalhq/ats-job-boards" {...ext}>
              storesignalhq/ats-job-boards
            </a>{" "}
            (CC BY 4.0)
          </li>
          <li>
            City names from{" "}
            <a href="https://www.geonames.org/" {...ext}>
              GeoNames
            </a>{" "}
            (CC BY 4.0)
          </li>
        </ul>
      </section>
    </Page>
  );
}
