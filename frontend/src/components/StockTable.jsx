const BADGES = {
  yes: { text: 'In stock', className: 'bg-ok/15 text-ok' },
  no: { text: 'Out of stock', className: 'bg-bad/10 text-bad' },
  unknown: { text: 'Unknown', className: 'bg-ink-700/60 text-ink-300' },
}

const stockOf = (store) => (store.in_stock === true ? 'yes' : store.in_stock === false ? 'no' : 'unknown')
const ORDER = { yes: 0, unknown: 1, no: 2 }

/** The stores Jarvis called and whether each has the item, in-stock stores first. */
export default function StockTable({ output }) {
  const stores = [...(output.stores || [])].sort((a, b) => ORDER[stockOf(a)] - ORDER[stockOf(b)])

  if (!stores.length) return <p className="text-ink-300">{output.message}</p>
  return (
    <div className="space-y-3">
      {output.message && <p className="text-ink-200">{output.message}</p>}
      <ul className="divide-y divide-ink-700/60 rounded-xl border border-ink-700/60">
        {stores.map((store, i) => {
          const badge = BADGES[stockOf(store)]
          return (
            <li key={`${store.business}-${i}`} className="flex items-start gap-3 px-3 py-3">
              <div className="min-w-0 flex-1">
                <p className="font-medium text-ink-100">
                  {store.business}
                  <span className={`ml-2 rounded-full px-2 py-0.5 text-xs ${badge.className}`}>{badge.text}</span>
                </p>
                {store.address && <p className="truncate text-xs text-ink-400">{store.address}</p>}
                {store.can_hold === true && <p className="text-xs text-ink-300">Can hold one for pickup</p>}
                {store.can_hold === false && <p className="text-xs text-ink-300">Can't hold one</p>}
                {store.notes && <p className="mt-0.5 text-xs text-ink-400">{store.status === 'checked' ? `“${store.notes}”` : store.notes}</p>}
              </div>
              {store.price && <p className="shrink-0 font-display text-lg font-semibold text-ink-100">{store.price}</p>}
            </li>
          )
        })}
      </ul>
    </div>
  )
}
