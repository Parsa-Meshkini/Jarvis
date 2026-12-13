import { Check, Pause, Play } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { chooseVoice, errorMessage, fetchVoices } from '../api'

/** Pick the voice Jarvis uses on calls. Previews are ElevenLabs' free sample clips. */
export default function VoicePicker() {
  const [data, setData] = useState(null)
  const [playing, setPlaying] = useState(null)
  const [saving, setSaving] = useState(null)
  const [error, setError] = useState('')
  const [expanded, setExpanded] = useState(false)
  const audio = useRef(null)

  useEffect(() => {
    fetchVoices().then(setData).catch((err) => setError(errorMessage(err)))
    return () => audio.current?.pause()
  }, [])

  const preview = (voice) => {
    audio.current?.pause()
    if (playing === voice.voice_id) { setPlaying(null); return }
    audio.current = new Audio(voice.preview_url)
    audio.current.onended = () => setPlaying(null)
    audio.current.play().catch(() => setPlaying(null))
    setPlaying(voice.voice_id)
  }

  const choose = async (voiceId) => {
    setSaving(voiceId)
    setError('')
    try {
      await chooseVoice(voiceId)
      setData((d) => ({ ...d, selected: voiceId }))
      setExpanded(false)
      audio.current?.pause()
      setPlaying(null)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setSaving(null)
    }
  }

  if (error && !data) return <p className="text-sm text-bad">{error}</p>
  if (!data) return <div className="h-24 animate-pulse rounded-2xl bg-ink-800/60" />
  if (!data.voices.length) {
    return <p className="text-sm text-ink-400">Add an ElevenLabs key to choose Jarvis's voice. Calls use Twilio's standard voice for now.</p>
  }

  const usage = data.usage
  const left = usage?.limit ? Math.max(0, usage.limit - usage.used) : null
  const current = data.voices.find((v) => v.voice_id === data.selected)
  const shown = expanded ? data.voices : current ? [current] : []
  return (
    <section aria-labelledby="voice-heading" className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex items-baseline gap-3">
          <h2 id="voice-heading" className="font-medium text-ink-100">Jarvis's voice</h2>
          <button type="button" className="text-sm text-brand-soft hover:underline" aria-expanded={expanded}
            onClick={() => setExpanded(!expanded)}>{expanded ? 'Done' : 'Change'}</button>
        </div>
        {left !== null && (
          <p className="text-xs text-ink-400">
            {left.toLocaleString()} of {usage.limit.toLocaleString()} free characters left this month
            {' '}· then Jarvis switches to Twilio's standard voice
          </p>
        )}
      </div>
      <ul className="grid gap-2 sm:grid-cols-2" role="radiogroup" aria-label="Jarvis's voice">
        {shown.map((v) => {
          const selected = data.selected === v.voice_id
          return (
            <li key={v.voice_id}
              className={`flex items-center gap-3 rounded-xl border px-3 py-2.5 transition-colors
                ${selected ? 'border-brand bg-brand/5' : 'border-ink-700/70 bg-ink-900 hover:border-ink-600'}`}>
              <button type="button" onClick={() => preview(v)} disabled={!v.preview_url}
                aria-label={`${playing === v.voice_id ? 'Stop' : 'Play'} ${v.name} sample`}
                className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-ink-800 text-ink-200 hover:bg-ink-700">
                {playing === v.voice_id ? <Pause size={16} /> : <Play size={16} />}
              </button>
              <button type="button" role="radio" aria-checked={selected} onClick={() => choose(v.voice_id)}
                disabled={!!saving} className="min-w-0 flex-1 text-left">
                <span className="block text-sm font-medium text-ink-100">{v.name}</span>
                <span className="block truncate text-xs text-ink-400">
                  {[v.style, v.accent, v.gender].filter(Boolean).join(' · ')}
                </span>
              </button>
              {selected && <Check size={16} className="shrink-0 text-brand-soft" aria-hidden />}
            </li>
          )
        })}
      </ul>
      {error && <p role="alert" className="text-sm text-bad">{error}</p>}
    </section>
  )
}
