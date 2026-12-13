// Live wording for a call that's working through a phone menu or waiting on hold.

export function clock(iso) {
  const seconds = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000))
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

/** "$55/month for 12 months (2-year term)" */
export function offerText(offer) {
  let text = offer.price
  if (offer.term) text += ` for ${offer.term}`
  if (offer.conditions) text += ` (${offer.conditions})`
  return text
}

/** "In the menu", "On hold 12:04", "Human answered, calling you"... or null for an ordinary call. */
export function holdPhase(call) {
  switch (call?.status) {
    case 'in-menu': return 'In the menu'
    case 'on-hold': return call.on_hold_since ? `On hold ${clock(call.on_hold_since)}` : 'On hold'
    case 'human-check': return 'Someone picked up, checking it’s a person'
    case 'transferring': return 'Human answered, calling you'
    case 'connected': return 'Connected to you'
    default: return null
  }
}
