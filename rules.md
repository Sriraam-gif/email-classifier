<!--
Your triage rules in plain English. This is the #1 tuning surface — the classifier is only
as good as this file. Injected into the Claude system prompt (and prompt-cached).
Add/remove lines freely; it's prose, not code.

The four labels:
  AI/Junk   = no useful value        AI/Info   = useful, but no action needed
  AI/Action = you need to do something   AI/Review = uncertain or risky -> look first
urgent / important are captured internally as metadata; they don't change the label.
-->

# Who I am
- Name: Sriraam. Role: Software Engineer.
- Emails about code I wrote, systems I maintain, PRs/reviews assigned to me, and
  job-related decisions directed at me personally are mine to act on.

# Always Junk
- Promotions, marketing newsletters, cold sales outreach, "you may also like", deals.
- Anything with a List-Unsubscribe header that isn't from a source I actively read.
- Automated bulk mail from no-reply addresses with no personal ask directed at me.

# Always Action (and mark important)
- Any email from my immediate family, regardless of content:
  - Ramakrishnan Srinivasan
  - Chitra Ramakrishnan
  - Saadhvee Ramakrishnan
- Any email that contains a direct, personal ask: a question I must answer, a decision
  I must make, a task I must complete, a deadline I must meet.
- Production incidents or outages on systems I own or am on-call for.

# Info, not action
- Threads where I am only on Cc and there is no ask directed specifically at me.
- Receipts, order confirmations, shipping updates, calendar invites I've already accepted.
- Automated status digests (CI/CD results, deployment summaries, monitoring reports)
  where no action is needed from me.
- Informational newsletters and posts from Quora, Medium, LinkedIn, and similar platforms.
- GitHub notifications for threads I'm subscribed to but not assigned or directly mentioned.

# Review (uncertain or risky)
- Anything that looks like phishing or a suspicious login / security alert.
- Any email involving money movement: invoices, payment requests, wire transfers, refunds.
- Legal or compliance matters.
- Anything you genuinely can't place — better I glance at it than mislabel it.

# Notes
- When unsure between Action and Info, lean Action. A missed task is worse than an extra glance.
- Mark `urgent` only for a real near-term deadline or a fast-moving situation.
- Mark `important` for high-stakes or consequential mail (family, production, job decisions).
- Urgency words alone ("URGENT", "ASAP") do NOT make something Action — weigh who sent it
  and whether the ask is genuinely directed at me.
