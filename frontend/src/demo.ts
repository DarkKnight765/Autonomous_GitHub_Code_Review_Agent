import type { History, Diff, Finding, Review } from './reviews'

// Synthetic review activity. Demo interactions stay in the current tab's query cache.
const repos = ['acme/checkout', 'acme/catalog']
const cases = [
  [
    'Fix checkout pricing',
    'pricing.py',
    'return unit_price + quantity',
    'Multiply the unit price by the quantity',
    'logic',
    'high',
  ],
  ['Paginate product results', 'products.py', 'return rows[start:start + limit]'],
  [
    'Stream inventory updates',
    'inventory.py',
    'events = list(stream)',
    'Read events in batches to keep memory bounded',
    'performance',
    'medium',
  ],
  ['Simplify address formatting', 'address.py', 'return street.strip()'],
  ['Validate shipping region', 'shipping.py', 'return region in allowed_regions'],
  [
    'Update cart tests',
    'test_cart.py',
    'assert cart.total()',
    'Check the exact total after removing an item',
    'tests',
    'low',
  ],
  [
    'Restrict order history',
    'orders.py',
    'return orders.all()',
    'Limit orders to the current customer',
    'security',
    'high',
  ],
  ['Normalize payment amounts', 'payments.py', 'return round(amount, 2)'],
  ['Cache tax rates', 'rates.py', 'return cached_rate(region)'],
  [
    'Handle empty search results',
    'search.py',
    'return results[0]',
    'Handle an empty result before indexing',
    'logic',
    'medium',
  ],
  ['Rename billing helper', 'billing.py', 'return calculate(invoice)'],
  ['Add receipt details', 'receipt.py', 'return render_receipt(purchase)'],
] as const
const example = (r: Review) => cases[Number(r.id.split('-')[1]) % cases.length]
export function demoHistory(): History {
  const now = Date.now() / 1000
  const rows = repos.flatMap((repo, repoIdx) =>
    Array.from({ length: repoIdx ? 10 : 32 }, (_, i): Review => {
      const key = i + repoIdx * 3
      const [title, file, , message, reviewer, severity] = cases[key % cases.length]
      const findings: Finding[] = message
        ? [
            {
              file,
              line: 9,
              title: message,
              reviewer,
              severity,
              vote: i === 5 ? 'false_positive' : i === 0 ? null : 'confirmed',
            },
          ]
        : []
      if (!key)
        findings.push({
          file: 'checkout.py',
          line: 8,
          title: 'Pass the required quantity to subtotal',
          reviewer: 'logic',
          severity: 'high',
        })
      const status = i === 8 ? 'superseded' : i === 14 ? 'failed' : 'done'
      const score =
        status === 'done'
          ? findings.length
            ? severity === 'high'
              ? 4
              : severity === 'medium'
                ? 7
                : 8
            : 9 + (i % 2)
          : null
      return {
        id: 'demo-' + key + '-' + repoIdx,
        repo,
        title,
        pr: 148 - i - repoIdx * 57,
        head: (0xd420bb7c - i * 5100231).toString(16),
        score,
        status,
        attempts: 1,
        created: now - (i ** 1.64 * 8600 + 660),
        duration: 12 + (i % 15),
        findings: status === 'done' ? findings : [],
        tokens_in: 4503 + ((i * 181) % 2321),
        tokens_out: 632 + i * 14,
        profile: 'specialists',
        models: ['Groq · sample'],
        error: status === 'failed' ? 'Analysis / TimeoutError' : undefined,
      }
    }),
  )
  return {
    rows,
    rules: { [repos[0]]: {}, [repos[1]]: { min_severity: 'medium' } },
    model: 'Groq · sample',
  }
}
export function demoDiff(row: Review): Diff {
  const [, path, line] = example(row)
  const patch =
    path === 'pricing.py'
      ? '@@ -7,3 +7,3 @@\n def subtotal(unit_price, quantity):\n     """Calculate the subtotal."""\n-    return unit_price * quantity\n+    ' +
        line
      : '@@ -8,1 +8,2 @@\n     # ' + row.title + '\n+    ' + line
  const files: Diff['files'] = [
    { path, patch, additions: 1, deletions: path === 'pricing.py' ? 1 : 0 },
  ]
  if (row.findings?.length === 2)
    files.push({
      path: 'checkout.py',
      patch:
        '@@ -6,2 +6,3 @@\n def checkout(unit_price):\n     """Charge for one item."""\n+    return subtotal(unit_price)',
      additions: 1,
      deletions: 0,
    })
  return { files }
}
