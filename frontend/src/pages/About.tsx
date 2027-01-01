import { Page } from "../components/Page";

export function About() {
  return (
    <Page title="About">
      <h1>About Lighthouse</h1>
      <p class="sub">A self-hosted job finder that collects postings from public sources and shows the ones that fit you.</p>
      <div class="card">
        <p>
          Sources: Greenhouse, Ashby, Lever, Arbeitnow, Hacker News ("Who is hiring") and We Work Remotely, plus Himalayas for remote roles.
        </p>
        <ul>
          <li>
            Remote jobs data from Himalayas (<a href="https://himalayas.app" target="_blank" rel="noopener noreferrer">himalayas.app</a>)
          </li>
          <li>
            Company job-board list from{" "}
            <a href="https://github.com/storesignalhq/ats-job-boards" target="_blank" rel="noopener noreferrer">
              storesignalhq/ats-job-boards
            </a>{" "}
            (CC BY 4.0)
          </li>
        </ul>
      </div>
    </Page>
  );
}
