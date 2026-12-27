import { useEffect, useRef, useState } from 'react'
import { Mic, X } from 'lucide-react'

type Recognition = {
  start(): void
  stop(): void
  abort(): void
  lang: string
  onstart: () => void
  onresult: (e: { results: { transcript: string }[][] }) => void
  onerror: (e: { error: string }) => void
  onend: () => void
}
type VoiceWindow = Window & {
  SpeechRecognition?: new () => Recognition
  webkitSpeechRecognition?: new () => Recognition
}

export function Voice({ set, disabled }: { set: (s: string) => void; disabled: boolean }) {
  const w = window as VoiceWindow
  const Engine = w.SpeechRecognition || w.webkitSpeechRecognition
  const current = useRef<Recognition | null>(null)
  const [mode, show] = useState(''),
    [error, fail] = useState('')
  function cancel() {
    const r = current.current
    current.current = null
    r?.abort()
    show('')
    fail('Voice input cancelled.')
  }
  useEffect(
    () => () => {
      const r = current.current
      current.current = null
      r?.abort()
    },
    [],
  )
  useEffect(() => {
    if (disabled && current.current) cancel()
  }, [disabled])
  if (!Engine || !window.isSecureContext)
    return (
      <button
        type="button"
        aria-label="Voice unavailable. Type your question."
        title="Voice unavailable. Type your question."
        disabled
      >
        <Mic size={20} />
      </button>
    )
  function begin() {
    let r: Recognition
    try {
      r = new Engine!()
    } catch {
      show('')
      fail('Voice unavailable. Type your question.')
      return
    }
    let captured = false
    r.onstart = () => {
      if (current.current === r) show('listening')
    }
    r.lang = 'en-IN'
    current.current = r
    r.onresult = (e) => {
      const text = e.results?.[0]?.[0]?.transcript?.trim()
      if (current.current === r && text) {
        captured = true
        set(text.slice(0, 240))
        current.current = null
        show('')
        fail('Review or edit your question before sending.')
      }
    }
    r.onerror = (e) => {
      if (current.current !== r) return
      current.current = null
      show('')
      fail(
        ['not-allowed', 'service-not-allowed'].includes(e.error)
          ? 'Microphone permission denied. Type your question.'
          : 'Voice unavailable. Type your question.',
      )
    }
    r.onend = () => {
      if (current.current === r) {
        current.current = null
        show('')
        if (!captured) fail('No speech detected. Try again or type your question.')
      }
    }
    try {
      show('permission')
      r.start()
    } catch {
      cancel()
      fail('Voice unavailable.')
    }
  }
  return (
    <>
      <button
        aria-label="Voice input" title="Voice input"
        type="button"
        disabled={!!mode || disabled}
        onClick={() => {
          fail('')
          show('consent')
        }}
      >
        <Mic size={21} />
      </button>
      {(mode || error) && (
        <div className="voice" role="status">
          {error ||
            (mode === 'consent'
              ? 'Your browser may send audio to a remote speech service. Review the transcript before sending.'
              : mode === 'permission'
                ? 'Allow microphone access to continue.'
                : mode === 'processing'
                  ? 'Processing speech…'
                  : 'Listening…')}
          {!mode && (
            <button type="button" aria-label="Dismiss voice status" title="Dismiss voice status" onClick={() => fail('')}>
              <X size={17} />
            </button>
          )}
          {mode && (
            <div className="flex gap-4">
              <button
                className="link"
                type="button"
                disabled={mode === 'processing' || disabled}
                onClick={
                  mode === 'consent'
                    ? begin
                    : () => {
                        show('processing')
                        try {
                          current.current?.stop()
                        } catch {
                          cancel()
                          fail('Voice unavailable. Type your question.')
                        }
                      }
                }
              >
                {mode === 'consent' ? 'Start microphone' : 'Stop'}
              </button>
              <button type="button" onClick={cancel}>
                Cancel
              </button>
            </div>
          )}
        </div>
      )}
    </>
  )
}
