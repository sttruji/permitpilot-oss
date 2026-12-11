import { Link } from 'react-router-dom'
import PageWrapper from '../../components/layout/PageWrapper'

export default function Terms() {
  return (
    <PageWrapper>
      <div className="max-w-3xl mx-auto px-4 sm:px-6 py-12">
        <Link
          to="/"
          className="text-sm text-gray-500 dark:text-zinc-400 hover:text-gray-700 dark:hover:text-zinc-200 transition-colors mb-6 inline-block"
        >
          ← Back to home
        </Link>

        <h1 className="text-2xl font-semibold text-gray-900 dark:text-gray-50 mb-2">Terms of Service</h1>
        <p className="text-sm text-gray-400 dark:text-zinc-500 mb-8">Effective date: August 24, 2026</p>

        <div className="prose prose-sm dark:prose-invert max-w-none space-y-6 text-gray-700 dark:text-zinc-300">

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">1. Acceptance</h2>
            <p>By creating an account or using PermitPilot ("Service"), you agree to these Terms of Service. If you do not agree, do not use the Service.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">2. What PermitPilot is</h2>
            <p>PermitPilot provides two AI-assisted tools for residential permit work in the jurisdictions we support (currently San José and San Francisco, California; Austin, Texas; and New York City):</p>
            <ul className="list-disc pl-5 space-y-1">
              <li><strong>Packet review (&quot;scan&quot;):</strong> a pre-submission check of a permit packet you already have, against the checklist for your city and permit type.</li>
              <li><strong>Permit builder:</strong> an assistant that assembles the document list your city requires from a conversation about your project, and drafts certain data sheets for you.</li>
            </ul>
            <p>Both are informational tools only. PermitPilot is <strong>not</strong> a licensed architect, engineer, contractor, or permit expediter, does not provide legal, architectural or engineering advice, and is not a substitute for any professional whose seal or licence your jurisdiction requires. A passing readiness score, a complete document list, or an accepted draft does not guarantee permit approval. Requirements, codes and forms change, and may have changed since we last updated ours.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">3. The permit builder and generated documents</h2>
            <p>This section applies when you use the permit builder.</p>
            <ul className="list-disc pl-5 space-y-1">
              <li><strong>Drafts are proposals until you accept them.</strong> A generated sheet is not part of your packet until you explicitly accept it. Accepting records your name and your signed-in account against that sheet.</li>
              <li><strong>You are responsible for what you accept.</strong> By accepting a draft you confirm you have reviewed it and that the information on it is accurate. You — not PermitPilot — are the applicant, and you are responsible for everything you submit to a permitting authority under your name.</li>
              <li><strong>We tell you what we assumed.</strong> Where a value is required and you have not stated it, the builder may fill in an assumption or derive a value, and it is labelled as such in the project. You are responsible for confirming or correcting these before you submit.</li>
              <li><strong>We will not produce sealed work.</strong> The builder does not draw plans and does not produce any document that requires a licensed professional&apos;s seal. Where a sheet needs an architect, engineer, surveyor, arborist or licensed trade, the builder says so and stops. Do not use PermitPilot output in place of that work.</li>
              <li><strong>Answers you cannot give stay unanswered.</strong> Where a fact is unknown, we mark the associated review unresolved rather than guessing. An unresolved item is not an approval.</li>
            </ul>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">4. Sharing and collaborators</h2>
            <p>You may invite other people — for example your architect, engineer or contractor — to view or edit a permit builder project, and may assign individual documents to them.</p>
            <ul className="list-disc pl-5 space-y-1">
              <li>You are responsible for who you invite. Inviting someone gives them access to that project&apos;s data, including the property address and any documents attached to it.</li>
              <li>Inviting someone causes us to send an email to the address you provide, on your behalf. Only invite addresses you are entitled to contact.</li>
              <li>Anyone who opens a shared project is subject to these Terms.</li>
              <li>You may revoke access at any time. Revocation is immediate going forward; it does not retrieve anything already viewed or downloaded.</li>
              <li>Only the project owner can share a project or pay for a scan of it.</li>
            </ul>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">5. Accounts</h2>
            <p>You must provide accurate information when creating an account. You are responsible for maintaining the security of your credentials. Notify us immediately at <a href="mailto:support@permitpilot.example" className="text-blue-600 dark:text-blue-400 hover:underline">support@permitpilot.example</a> if you believe your account has been compromised.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">6. Payments and subscriptions</h2>
            <ul className="list-disc pl-5 space-y-1">
              <li>Subscription plans are billed monthly or annually via Stripe. Prices are listed on the Pricing page.</li>
              <li>Unused scans roll over for one billing period, then expire.</li>
              <li>You may cancel your subscription at any time through the billing portal. Cancellation takes effect at the end of the current billing period; no partial refunds are issued.</li>
              <li>Pay-as-you-go scans are non-refundable once the scan pipeline has started.</li>
              <li>Building a project is included with your account. A scan launched from a permit builder project is an ordinary scan and draws on the same subscription allowance, complimentary credit, or single payment as one started from an upload.</li>
              <li>We reserve the right to change pricing with 30 days' notice to subscribers.</li>
            </ul>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">7. Acceptable use</h2>
            <p>You may not:</p>
            <ul className="list-disc pl-5 space-y-1">
              <li>Upload documents you do not have the right to share, or enter property information you have no legitimate interest in.</li>
              <li>Attempt to reverse-engineer, scrape, or abuse the Service.</li>
              <li>Use the Service for any unlawful purpose.</li>
              <li>Resell or sublicense access to the Service without our written permission.</li>
              <li>Present PermitPilot output as the work of a licensed professional, or use it to satisfy a requirement that a licensed professional prepare or seal a document.</li>
              <li>Alter a generated sheet to misstate a fact, or accept a draft in the name of a person who has not reviewed it.</li>
            </ul>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">8. Intellectual property</h2>
            <p>You retain ownership of documents you upload and of the project information you enter. By uploading or entering it, you grant PermitPilot a limited licence to process it to provide the Service.</p>
            <p>Draft sheets the builder generates for your project are yours to use for that project and for any permit application arising from it, including after your subscription ends. PermitPilot retains all rights to the software, models, checklists, prompts, templates and report formats used to produce them.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">9. Disclaimer of warranties</h2>
            <p>The Service is provided "as is" without warranties of any kind, express or implied. We do not warrant that scan results, document lists, generated drafts, or code and form references are complete, accurate or current, or that following our recommendations will result in permit approval. Permitting requirements differ by jurisdiction and change without notice. Always consult a licensed professional, and confirm requirements with your permitting authority, before submitting.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">10. Limitation of liability</h2>
            <p>To the maximum extent permitted by law, PermitPilot's total liability for any claim arising out of or related to the Service shall not exceed the amount you paid us in the 12 months preceding the claim. We are not liable for indirect, incidental, or consequential damages.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">11. Termination</h2>
            <p>We may suspend or terminate accounts that violate these Terms, with or without notice. You may delete your account at any time by contacting us.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">12. Governing law</h2>
            <p>These Terms are governed by the laws of the State of California, without regard to conflict of law principles. Disputes shall be resolved in the courts of Santa Clara County, California.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">13. Changes</h2>
            <p>We may update these Terms. We will notify you of material changes by email. Continued use after changes constitutes acceptance.</p>
          </section>

          <section>
            <h2 className="text-base font-semibold text-gray-900 dark:text-gray-50 mb-2">14. Contact</h2>
            <p>Questions? Email <a href="mailto:support@permitpilot.example" className="text-blue-600 dark:text-blue-400 hover:underline">support@permitpilot.example</a>.</p>
          </section>

        </div>
      </div>
    </PageWrapper>
  )
}
