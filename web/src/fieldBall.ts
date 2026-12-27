// Position and velocity use CSS pixels and seconds, independent of refresh rate.
const radius = 11
const maxSpeed = 360
const friction = 2.1
const restitution = 0.56
const editor = 'input,textarea,[contenteditable=true]'

export function attachBall(ball: HTMLImageElement) {
  const field = ball.parentElement!.querySelector<HTMLElement>('.oval')!
  const capable = matchMedia('(any-hover: hover) and (any-pointer: fine) and (prefers-reduced-motion: no-preference) and (forced-colors: none)')
  let x = 0, y = 0, vx = 0, vy = 0, angle = 0
  let cx = 0, cy = 0, rx = 1, ry = 1, top = 0, bottom = 0
  let frame = 0, last = 0, sample = 0, px = 0, py = 0

  function paint() {
    ball.style.transform = `translate3d(${x}px,${y}px,0) rotate(${angle}rad)`
  }

  function constrain() {
    // The rope extends beyond the viewport. Keep rolls below the header.
    if (y < top || y > bottom) {
      vy = (y < top ? 1 : -1) * Math.abs(vy) * restitution
      y = Math.max(top, Math.min(bottom, y))
    }
    const dx = (x - cx) / rx, dy = (y - cy) / ry
    const distance = Math.hypot(dx, dy)
    if (distance <= 1) return
    x = cx + dx * rx / distance
    y = cy + dy * ry / distance
    // Reflect only the outward velocity along the ellipse normal.
    const nx = dx / rx, ny = dy / ry
    const impulse = (1 + restitution) * Math.max(0, vx * nx + vy * ny) / (nx * nx + ny * ny)
    vx -= impulse * nx
    vy -= impulse * ny
  }

  function resize() {
    const rect = field.getBoundingClientRect()
    const oldCX = cx, oldCY = cy
    cx = rect.left + rect.width / 2
    cy = rect.top + rect.height / 2
    rx = Math.max(1, rect.width / 2 - radius - 3)
    ry = Math.max(1, rect.height / 2 - radius - 3)
    bottom = innerHeight - radius
    top = Math.min(bottom, (document.querySelector('header')?.offsetHeight ?? 0) + radius)
    x = oldCX ? x * cx / oldCX : cx - rx * .96
    y = oldCY ? y * cy / oldCY : cy - ry * .22
    sample = 0
    constrain()
    paint()
  }

  function roll(now: number) {
    const dt = Math.min(.04, Math.max(0, now - last) / 1000)
    last = now
    const decay = Math.exp(-friction * dt)
    const travel = (1 - decay) / friction
    x += vx * travel
    y += vy * travel
    angle += Math.sign(Math.abs(vx) >= Math.abs(vy) ? vx : vy) * Math.hypot(vx, vy) * travel / radius
    vx *= decay
    vy *= decay
    constrain()
    paint()
    if (Math.hypot(vx, vy) > 2) frame = requestAnimationFrame(roll)
    else frame = vx = vy = 0
  }

  let target: Element | null = null
  let onField = false
  let typing = false

  function focusChanged() {
    typing = !!document.activeElement?.matches(editor)
    resetSample()
    if (typing) {
      cancelAnimationFrame(frame)
      frame = vx = vy = 0
    }
  }

  function resetSample() {
    sample = 0
    target = null
  }

  function steer(event: PointerEvent) {
    if (typing || event.pointerType !== 'mouse' || event.buttons || !(event.target instanceof Element)) {
      resetSample()
      return
    }
    // Let CSS decide where strokes count. Read once per hit target, never per frame.
    if (target !== event.target) {
      target = event.target
      onField = getComputedStyle(target).cursor.includes('cricket-bat.svg')
      if (!onField) sample = 0
    }
    if (!onField) return
    const dt = (event.timeStamp - sample) / 1000
    const dx = event.clientX - px, dy = event.clientY - py
    const fresh = !sample || dt > .12
    sample = event.timeStamp
    px = event.clientX
    py = event.clientY
    if (fresh || dt <= 0 || (!dx && !dy)) return
    // Blend recent strokes instead of snapping to a new heading on reversal.
    const scale = Math.min(.56 / dt, maxSpeed / Math.hypot(dx, dy))
    const weight = 1 - Math.exp(-Math.min(dt, .035) / .095)
    vx += (dx * scale - vx) * weight
    vy += (dy * scale - vy) * weight
    if (!frame && Math.hypot(vx, vy) > 2) {
      last = performance.now()
      frame = requestAnimationFrame(roll)
    }
  }

  function stop() {
    document.removeEventListener('focusin', focusChanged, true)
    document.removeEventListener('focusout', focusChanged, true)
    document.removeEventListener('pointerdown', resetSample, true)
    document.removeEventListener('scroll', resetSample, true)
    document.removeEventListener('lostpointercapture', resetSample, true)
    window.removeEventListener('pointermove', steer)
    window.removeEventListener('resize', resize)
    document.documentElement.removeEventListener('pointerleave', resetSample)
    cancelAnimationFrame(frame)
    frame = sample = vx = vy = 0
    ball.hidden = true
  }

  function sync() {
    const settings = document.documentElement.dataset
    if (document.hidden || !capable.matches || settings.reduce === 'true' ||
        settings.standardCursor === 'true' || document.querySelector('dialog[open]')) {
      stop()
    } else if (ball.hidden) {
      resize()
      ball.hidden = false
      focusChanged()
      document.addEventListener('focusin', focusChanged, true)
      document.addEventListener('focusout', focusChanged, true)
      document.addEventListener('pointerdown', resetSample, true)
      document.addEventListener('scroll', resetSample, true)
      document.addEventListener('lostpointercapture', resetSample, true)
      window.addEventListener('pointermove', steer, { passive: true })
      window.addEventListener('resize', resize)
      document.documentElement.addEventListener('pointerleave', resetSample)
    }
  }

  capable.addEventListener('change', sync)
  document.addEventListener('visibilitychange', sync)
  document.addEventListener('toggle', sync, true)
  window.addEventListener('appearance', sync)
  window.addEventListener('storage', sync)
  sync()
  return () => {
    stop()
    capable.removeEventListener('change', sync)
    document.removeEventListener('visibilitychange', sync)
    document.removeEventListener('toggle', sync, true)
    window.removeEventListener('appearance', sync)
    window.removeEventListener('storage', sync)
  }
}
