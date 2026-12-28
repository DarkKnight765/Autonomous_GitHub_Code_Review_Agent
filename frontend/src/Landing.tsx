import { useState } from 'react'
import {
  ArrowRight,
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  CodeXml,
  FileCode2,
  FlaskConical,
  GitPullRequest,
  Gauge,
  Menu,
  ShieldCheck,
  Workflow,
  MessagesSquare,
  ScanSearch,
  X,
} from 'lucide-react'
import { MarkGithubIcon } from '@primer/octicons-react'
import { Button } from '@/components/ui/button'
import { docs, github, Logo, ThemeButton, type Session } from './shared'
import mark from './mark.svg'
import './landing.css'

const findings = [
  {
    file: 'pricing.py',
    line: 7,
    id: '5070759672',
    message: 'The subtotal adds the quantity to the price. Multiply them to calculate the total.',
    before: 'return unit_price + quantity',
    after: 'return unit_price * quantity',
  },
  {
    file: 'checkout.py',
    line: 6,
    id: '5070759669',
    message: 'This call omits the required quantity. Pass 1 when checking out a single item.',
    before: 'return subtotal(unit_price)',
    after: 'return subtotal(unit_price, 1)',
  },
]
function Preview() {
  const [index, setIndex] = useState(0)
  const { file, line, id, message, before, after } = findings[index]
  return (
    <section aria-label="Example review from pull request 7" className="preview">
      <div className="preview-title">
        <GitPullRequest size={18} />
        <b>
          Fix checkout pricing <span>#7</span>
        </b>
        <span className="review-state">
          <CircleCheck size={14} />
          Reviewed
        </span>
      </div>
      <div className="preview-file">
        <FileCode2 size={16} /> {file}
        <span className="ml-auto">Python</span>
      </div>
      <div className="source" aria-live="polite">
        <div>
          <span>{line}</span>
          <code>
            <em>def</em> <b>{index ? 'checkout' : 'subtotal'}</b>(
            {index ? 'unit_price' : 'unit_price, quantity'}):
          </code>
        </div>
        <div>
          <span>{line + 1}</span>
          <code>
            {' '}
            <i>{index ? '"""Charge for one item."""' : '"""Calculate the subtotal."""'}</i>
          </code>
        </div>
        <div className="marked">
          <span>{line + 2}</span>
          <code>
            {' '}
            <em>return</em> {before.slice(7)}
          </code>
        </div>
      </div>
      <article className="comment">
        <div className="flex items-center gap-2">
          <img src={mark} alt="" width="21" />
          <strong>AGCRA</strong>
          <span className="severity-chip">High severity</span>
          <a
            className="ml-auto"
            href={github + '/pull/7#discussion_r' + id}
            aria-label="View this comment on GitHub"
            title="View this comment on GitHub"
            target="_blank"
            rel="noreferrer"
          >
            <ArrowUpRight size={17} />
          </a>
        </div>
        <p>{message}</p>
        <div className="patch">
          <code>− {before}</code>
          <code>+ {after}</code>
        </div>
      </article>
      <div className="carousel">
        <span>{index + 1} of 2 findings</span>
        <div className="flex gap-1.5">
          <button aria-label="Previous finding" onClick={() => setIndex(1 - index)}>
            <ChevronLeft size={16} />
          </button>
          <button aria-label="Next finding" onClick={() => setIndex(1 - index)}>
            <ChevronRight size={16} />
          </button>
        </div>
      </div>
    </section>
  )
}
const specialties = [
  [
    CodeXml,
    'Logic',
    'Trace calls between files and catch broken signatures, incorrect calculations, and edge cases.',
  ],
  [
    ShieldCheck,
    'Security',
    'Review changes to permissions, input validation, and the way sensitive data is handled.',
  ],
  [
    Gauge,
    'Performance',
    'Spot repeated queries, unnecessary work, and loops that grow with your data.',
  ],
  [
    FlaskConical,
    'Tests',
    'Find missing coverage for regressions and assertions that pass for the wrong reason.',
  ],
] as const
const steps = [
  [
    GitPullRequest,
    'Open a pull request',
    'The GitHub App queues a review for the latest commit in a connected repository.',
  ],
  [
    ScanSearch,
    'Follow the change',
    'AGCRA finds related code, including unchanged callers, and checks proposed findings against the diff.',
  ],
  [
    MessagesSquare,
    'Review the feedback',
    'One GitHub review brings the findings together. Rate comments and tune the rules in your dashboard.',
  ],
] as const

function Waves() {
  return (
    <svg className="waves" viewBox="0 0 1440 680" preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <linearGradient id="current">
          <stop offset="0%" stopColor="#1f8efe" stopOpacity="0" />
          <stop offset="42%" stopColor="#3687fb" stopOpacity=".25" />
          <stop offset="70%" stopColor="#00e6c6" stopOpacity=".88" />
          <stop offset="100%" stopColor="#43ffd4" stopOpacity=".4" />
        </linearGradient>
      </defs>
      <g stroke="url(#current)" strokeWidth=".9" fill="none">
        {Array.from({ length: 44 }, (_, i) => (
          <path
            key={i}
            d={`M 0 ${385 + i * 5} C 405 ${400 + i * 6} 520 ${820 - i * 5} 840 ${513 - i * 1.5} S 1190 ${70 + i * 8} 1480 ${52 + i * 4.9}`}
          />
        ))}
      </g>
    </svg>
  )
}
export function Landing({ session }: { session?: Session }) {
  const [menu, open] = useState(false)
  return (
    <div className="landing">
      <header className="sitebar">
        <div className="shell">
          <Logo />
          <nav className={menu ? 'opened' : ''} aria-label="Main" onClick={() => open(false)}>
            <a href="#features">Features</a>
            <a href="#workflow">How it works</a>
            <a href={docs} target="_blank" rel="noreferrer">
              Docs <ArrowUpRight size={14} />
            </a>
          </nav>
          <div className="actions">
            <ThemeButton />
            <Button asChild variant="outline" className="login">
              <a
                href={
                  session?.signed_in
                    ? '#dashboard'
                    : session?.configured === false
                      ? docs
                      : '/auth/login'
                }
                title={
                  session?.signed_in
                    ? 'Open workspace'
                    : session?.configured === false
                      ? 'Set up the GitHub App'
                      : 'Owner sign-in with GitHub'
                }
              >
                <MarkGithubIcon size={17} />
                {session?.signed_in ? (
                  'Dashboard'
                ) : session?.configured === false ? (
                  'Setup guide'
                ) : (
                  <>
                    Sign in<span className="hidden sm:inline"> with GitHub</span>
                  </>
                )}
              </a>
            </Button>
            <Button
              size="icon"
              variant="ghost"
              aria-expanded={menu}
              aria-label="Toggle menu"
              className="md:hidden"
              onClick={() => open(!menu)}
            >
              {menu ? <X /> : <Menu />}
            </Button>
          </div>
        </div>
      </header>
      <main>
        <div className="hero">
          <Waves />
          <div className="shell hero-layout">
            <section className="pitch">
              <div className="kicker">
                <Workflow size={16} />
                AI-powered code review
              </div>
              <h1>
                Catch bugs
                <br />
                <span>before you merge.</span>
              </h1>
              <p>
                AGCRA reviews your GitHub pull requests across files and delivers verified feedback
                right where you code.
              </p>
              <div className="hero-actions">
                <Button asChild>
                  <a href="#demo">
                    Explore demo <ArrowRight />
                  </a>
                </Button>
                <Button asChild variant="outline">
                  <a href={github} target="_blank" rel="noreferrer">
                    <MarkGithubIcon /> View on GitHub
                  </a>
                </Button>
              </div>
            </section>
            <Preview />
          </div>
        </div>
        <section className="shell band" id="features">
          <div className="eyebrow">Review engine</div>
          <h2>Four specialists. One review.</h2>
          <div className="specialists">
            {specialties.map(([Icon, name, text]) => (
              <article key={name}>
                <Icon />
                <h3>{name}</h3>
                <p>{text}</p>
              </article>
            ))}
          </div>
        </section>
        <section className="shell band" id="workflow">
          <div className="eyebrow">How it works</div>
          <h2>From pull request to feedback</h2>
          <div className="steps">
            {steps.map(([Icon, title, body], i) => (
              <article key={title}>
                <div>
                  <Icon /> 0{i + 1}
                </div>
                <h3>{title}</h3>
                <p>{body}</p>
              </article>
            ))}
          </div>
          <a
            className="review-link"
            href={github + '/pull/7#pullrequestreview-6526450794'}
            target="_blank"
            rel="noreferrer"
          >
            See the review on GitHub <ArrowUpRight size={16} />
          </a>
        </section>
      </main>
      <footer className="shell">
        <Logo />
        <a href={docs}>Documentation</a>
        <a href={github}>GitHub</a>
        <a href={github + '/tree/main/benchmarks'}>Benchmarks</a>
        <a href="/health">Service health</a>
      </footer>
    </div>
  )
}
