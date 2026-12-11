import { Link } from 'react-router-dom'
import PageWrapper from '../../components/layout/PageWrapper'

export default function PrivacyPolicy() {
  return (
    <PageWrapper>
      <div className="max-w-3xl mx-auto px-4 sm:px-6 py-12">
        <Link
          to="/"
          className="text-sm text-gray-500 dark:text-zinc-400 hover:text-gray-700 dark:hover:text-zinc-200 transition-colors mb-6 inline-block"
        >
          ← Back to home
        </Link>

        <h1 className="text-2xl font-semibold text-gray-900 dark:text-gray-50 mb-2">Privacy Policy</h1>
        <p className="text-sm text-gray-400 dark:text-zinc-500 mb-8">Effective date: August 24, 2026</p>

        <div className="prose prose-sm dark:prose-invert max-w-none space-y-6 text-gray-700 dark:text-zinc-300">

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">1. Who we are</h2>
            <p>PermitPilot ("we", "us", "our") operates permitpilot.example, a residential permit assistance service covering San José and San Francisco, California; Austin, Texas; and New York City. Contact us at <a href="mailto:support@permitpilot.example" className="text-blue-600 dark:text-blue-400 hover:underline">support@permitpilot.example</a>.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">2. Information we collect</h2>
            <ul className="list-disc pl-5 space-y-1">
              <li><strong>Account information:</strong> name and email address when you sign up or use Google OAuth.</li>
              <li><strong>Uploaded documents:</strong> PDF permit packet files you submit for review, and files you or a collaborator attach to a permit builder project.</li>
              <li><strong>Project information you tell us:</strong> what you type into the permit builder — including the <strong>property address</strong>, lot size, year built, scope of work, and answers about the site such as trees, flood zone or septic. We store the conversation itself so a project can be reopened where you left it, along with what we inferred from it and whether each value came from you, was derived, or was assumed by us.</li>
              <li><strong>Collaborator details:</strong> the email address of anyone you invite to a project, the role you gave them, and whether and when they opened it.</li>
              <li><strong>Draft records:</strong> generated sheets, and — when you accept one — the name you typed and the account that was signed in at the time.</li>
              <li><strong>Payment information:</strong> billing is handled by Stripe. We store only your Stripe customer ID — we never see or store raw card numbers.</li>
              <li><strong>Usage data:</strong> review history, scan results, and outcomes you optionally report after city submission.</li>
              <li><strong>Log data:</strong> server logs including IP address, browser type, and request metadata for security and debugging.</li>
            </ul>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">3. How we use your information</h2>
            <ul className="list-disc pl-5 space-y-1">
              <li>To run the permit review pipeline and return results to you.</li>
              <li>To assemble your document list, work out which reviews your project triggers, and generate draft sheets.</li>
              <li>To manage your account, subscription, and scan quota.</li>
              <li>To send transactional emails (email verification, password reset, receipts) and, when you ask us to, a project invitation to a collaborator you name.</li>
              <li>To improve our models and checklists using aggregated, anonymised scan data.</li>
              <li>To respond to support requests.</li>
            </ul>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">4. Document and project handling</h2>
            <p>Uploaded permit documents are processed by our AI pipeline and stored to serve your review results and scan history. We do not sell your documents or project information, and we do not share them with third parties except the processors listed below and the people you choose to invite.</p>
            <p>Documents may be retained for up to 90 days after your last active scan to support re-scans and history. Permit builder projects — including the conversation, the values we extracted, and any drafts — are retained while your account is open, so that a project you return to months later is still there. You may delete a project or request earlier deletion by contacting us.</p>
            <p>One record survives deletion of a draft: where you accepted a generated sheet, we keep the fact that it was accepted, by whom, and when. That is the record of a person taking responsibility for a document that may have been filed with a permitting authority, and deleting it would destroy an audit trail rather than protect privacy. Tell us if you need it removed and we will discuss it with you.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">5. Sharing a project with other people</h2>
            <p>When you invite somebody to a permit builder project, they can see that project&apos;s contents — including the property address, the answers you gave, the document list, and any files attached to it. We email the address you provide to tell them so.</p>
            <p>Invitations are matched to an email address rather than an account, so an invitee must be signed in with, and have verified, the address you invited. You can revoke access at any time; revocation stops future access but cannot retrieve anything already seen or downloaded. We keep a record that a share existed and when it was revoked.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">6. Third-party services</h2>
            <ul className="list-disc pl-5 space-y-1">
              <li><strong>Anthropic Claude:</strong> AI analysis of your permit documents, and of the messages you send the permit builder. Both your documents and your chat messages are sent to Anthropic's API under their enterprise data privacy terms.</li>
              <li><strong>Stripe:</strong> payment processing. Subject to <a href="https://stripe.com/privacy" target="_blank" rel="noopener noreferrer" className="text-blue-600 dark:text-blue-400 hover:underline">Stripe's privacy policy</a>.</li>
              <li><strong>Google OAuth:</strong> optional sign-in. Subject to Google's privacy policy.</li>
              <li><strong>Resend:</strong> transactional email delivery.</li>
              <li><strong>Railway / Cloudflare:</strong> infrastructure hosting and CDN.</li>
            </ul>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">7. Data retention and deletion</h2>
            <p>You may request deletion of your account and associated data at any time by emailing <a href="mailto:support@permitpilot.example" className="text-blue-600 dark:text-blue-400 hover:underline">support@permitpilot.example</a>. We will delete your data within 30 days, except where retention is required by law or for legitimate billing dispute resolution.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">8. Security</h2>
            <p>We use industry-standard security practices including encrypted connections (HTTPS), hashed passwords (bcrypt), JWT authentication with short-lived tokens, and rate limiting. No method of transmission over the internet is 100% secure.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">9. Children's privacy</h2>
            <p>PermitPilot is not directed at children under 13. We do not knowingly collect personal information from children.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">10. Changes to this policy</h2>
            <p>We may update this policy from time to time. We will notify you of material changes by email or by posting a notice on the site. Continued use after changes constitutes acceptance.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">11. Contact</h2>
            <p>Questions about this policy? Email us at <a href="mailto:support@permitpilot.example" className="text-blue-600 dark:text-blue-400 hover:underline">support@permitpilot.example</a>.</p>
          </section>

        </div>
      </div>
    </PageWrapper>
  )
}
