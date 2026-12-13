import { useEffect, useRef } from 'react'
import * as THREE from 'three'

/**
 * Apple-style scroll story: a pinned 3D scene that changes shape as you scroll.
 *   Meet Jarvis, a scattered cloud gathers into the sphere
 *   It listens, the sphere opens into the voice ring (the logo) and pulses
 *   It calls, signal rings ripple outward, the camera pushes in
 *   It's booked, the points re-form into a check mark
 * Scrolling back plays it in reverse. Reduced motion gets the chapters as plain text.
 */
const CHAPTERS = [
  { title: 'Meet Jarvis.', body: 'Your assistant for the errands that need a phone call.' },
  { title: 'It listens.', body: 'Say what you need in plain words, Jarvis plans every step and checks your calendar.' },
  { title: 'It makes the call.', body: 'Jarvis phones the business, talks to a real person, and handles the back-and-forth.' },
  { title: "It's booked.", body: 'The time lands in your calendar with a reminder. You never picked up the phone.' },
]
const N = 2200
const STAGES = 4 // scroll runs 0..4: cloud → sphere(1) → ring(2) → ring, calling(3) → check(4)
// Radius (scene units) that must stay inside the frame: the pulsing ring is the widest shape.
const FIT_RADIUS = 1.8
const FOV = 38
const smooth = (t) => t * t * (3 - 2 * t)
const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v))

function shapes() {
  const cloud = new Float32Array(N * 3)
  const sphere = new Float32Array(N * 3)
  const ring = new Float32Array(N * 3)
  const check = new Float32Array(N * 3)
  const golden = Math.PI * (3 - Math.sqrt(5))
  // The check mark: two strokes, sampled evenly with a little thickness.
  const a = [-1.25, 0.05], b = [-0.45, -0.75], c = [1.35, 0.95]
  const l1 = Math.hypot(b[0] - a[0], b[1] - a[1])
  const l2 = Math.hypot(c[0] - b[0], c[1] - b[1])
  for (let i = 0; i < N; i++) {
    const v = new THREE.Vector3().randomDirection().multiplyScalar(2 + Math.random() * 2.5)
    cloud.set([v.x, v.y, v.z], i * 3)

    const y = 1 - (i / (N - 1)) * 2
    const r = Math.sqrt(1 - y * y)
    sphere.set([Math.cos(golden * i) * r * 1.3, y * 1.3, Math.sin(golden * i) * r * 1.3], i * 3)

    // Voice ring: points along 48 radial bars around a circle, like the logo.
    const angle = ((i % 48) / 48) * Math.PI * 2
    const along = 0.95 + (Math.floor(i / 48) / (N / 48)) * 0.45
    ring.set([Math.cos(angle) * along, Math.sin(angle) * along, (Math.random() - 0.5) * 0.08], i * 3)

    const s = (i / N) * (l1 + l2)
    const [p, q, t] = s < l1 ? [a, b, s / l1] : [b, c, (s - l1) / l2]
    check.set([p[0] + (q[0] - p[0]) * t + (Math.random() - 0.5) * 0.12,
               p[1] + (q[1] - p[1]) * t + (Math.random() - 0.5) * 0.12, (Math.random() - 0.5) * 0.12], i * 3)
  }
  return { cloud, sphere, ring, check }
}

export default function ScrollStory() {
  const section = useRef(null)
  const stage = useRef(null)
  const captions = useRef([])
  const reduceMotion = typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches

  useEffect(() => {
    if (reduceMotion || !stage.current) return undefined
    const el = stage.current
    const dark = window.matchMedia('(prefers-color-scheme: dark)').matches

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
    Object.assign(renderer.domElement.style, { width: '100%', height: '100%', display: 'block' })
    el.appendChild(renderer.domElement)
    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 100)
    let fitZ = 5.6
    const group = new THREE.Group()
    scene.add(group)

    const { cloud, sphere, ring, check } = shapes()
    const targets = [cloud, sphere, ring, ring, check]
    const positions = new Float32Array(cloud)
    const colors = new Float32Array(N * 3)
    const geometry = new THREE.BufferGeometry()
    geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3))
    geometry.setAttribute('color', new THREE.BufferAttribute(colors, 3))
    group.add(new THREE.Points(geometry, new THREE.PointsMaterial({
      size: 0.034, vertexColors: true, transparent: true, depthWrite: false,
      blending: dark ? THREE.AdditiveBlending : THREE.NormalBlending,
    })))

    const violet = new THREE.Color('#6C63FF')
    const cyan = new THREE.Color(dark ? '#4FD8FF' : '#0090B8')
    const green = new THREE.Color(dark ? '#34D17A' : '#16793F')
    const signal = Array.from({ length: 3 }, (_, i) => {
      const m = new THREE.Mesh(new THREE.TorusGeometry(1.45, 0.012, 8, 160),
        new THREE.MeshBasicMaterial({ color: i % 2 ? cyan : violet, transparent: true, opacity: 0 }))
      scene.add(m)
      return m
    })

    const resize = () => {
      renderer.setSize(el.clientWidth, el.clientHeight, false)
      camera.aspect = el.clientWidth / Math.max(el.clientHeight, 1)
      camera.updateProjectionMatrix()
      // Back the camera off until FIT_RADIUS fits the narrower side of the frame,
      // so the shapes are never cut off, on a phone or a wide screen.
      const halfFov = Math.tan(THREE.MathUtils.degToRad(FOV / 2))
      fitZ = FIT_RADIUS / (halfFov * Math.min(1, camera.aspect))
    }
    const observer = new ResizeObserver(resize)
    observer.observe(el)
    resize()

    let shown = 0 // eased scroll position, 0..STAGES
    let frame = 0
    const clock = new THREE.Timer() // THREE.Clock is deprecated
    const tmp = new THREE.Color()
    const render = () => {
      clock.update()
      const t = clock.getElapsed()
      const rect = section.current.getBoundingClientRect()
      const target = clamp(-rect.top / Math.max(rect.height - window.innerHeight, 1)) * STAGES
      shown += (target - shown) * 0.08 // a little inertia, like Apple's pages

      const step = Math.min(Math.floor(shown), STAGES - 1)
      const mix = smooth(clamp(shown - step))
      const from = targets[step], to = targets[step + 1]
      const speaking = clamp(1 - Math.abs(shown - 2.5) / 1.2) // the ring pulses while listening and calling
      const booked = clamp((shown - 3.4) / 0.6)
      for (let i = 0; i < N; i++) {
        const k = i * 3
        let x = from[k] + (to[k] - from[k]) * mix
        let y = from[k + 1] + (to[k + 1] - from[k + 1]) * mix
        if (speaking > 0) {
          const pulse = 1 + speaking * 0.12 * Math.sin(t * 6 + (i % 48) * 0.7)
          x *= pulse
          y *= pulse
        }
        positions[k] = x
        positions[k + 1] = y
        positions[k + 2] = from[k + 2] + (to[k + 2] - from[k + 2]) * mix
        tmp.copy(violet).lerp(cyan, clamp((sphere[k + 1] / 1.3 + 1) / 2)).lerp(green, booked)
        colors.set([tmp.r, tmp.g, tmp.b], k)
      }
      geometry.attributes.position.needsUpdate = true
      geometry.attributes.color.needsUpdate = true

      // Spin while it's a sphere; face the viewer for the ring and the check.
      const flat = clamp(shown - 1)
      group.rotation.y = (1 - flat) * t * 0.3
      group.rotation.x = (1 - flat) * 0.2
      // The call: rings ripple out and the camera pushes in.
      const calling = clamp(1 - Math.abs(shown - 3) * 1.6)
      camera.position.z = fitZ * (1 - calling * 0.08)
      signal.forEach((ring, i) => {
        const phase = (t / 1.8 + i / 3) % 1
        ring.scale.setScalar(1 + phase * 0.12) // stays inside the frame, fading out as it grows
        ring.material.opacity = calling * (1 - phase) * 0.6
      })

      // Captions: chapter i peaks at scroll stage i + 1.
      captions.current.forEach((node, i) => {
        if (!node) return
        const o = clamp(1 - Math.abs(shown - (i + 1)) * 1.6)
        node.style.opacity = o
        node.style.transform = `translateY(${(1 - o) * (shown < i + 1 ? 24 : -24)}px)`
      })

      renderer.render(scene, camera)
      frame = requestAnimationFrame(render)
    }
    render()

    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
      scene.traverse((o) => { o.geometry?.dispose(); o.material?.dispose() })
      renderer.dispose()
      renderer.domElement.remove()
    }
  }, [reduceMotion])

  if (reduceMotion) {
    return (
      <section className="mx-auto max-w-3xl space-y-14 px-4 py-24 sm:px-6" aria-label="How Jarvis works">
        {CHAPTERS.map((c) => (
          <div key={c.title}>
            <h2 className="font-display text-4xl font-bold text-ink-100">{c.title}</h2>
            <p className="mt-3 text-lg text-ink-300">{c.body}</p>
          </div>
        ))}
      </section>
    )
  }

  return (
    <section ref={section} className="relative h-[500vh]" aria-label="How Jarvis works">
      <div className="sticky top-0 grid h-[100dvh] items-center overflow-hidden lg:grid-cols-2">
        <div aria-hidden className="pointer-events-none absolute left-1/2 top-1/2 h-[36rem] w-[36rem] -translate-x-1/2 -translate-y-1/2 rounded-full bg-brand/15 blur-[120px] lg:left-3/4" />
        <div ref={stage} className="absolute inset-x-0 top-0 bottom-64 sm:bottom-72 lg:relative lg:inset-auto lg:order-2 lg:h-full"
          aria-hidden="true" />
        <div className="relative z-10 mx-auto h-56 w-full max-w-xl self-end px-6 pb-12 text-center sm:pb-16 lg:order-1 lg:self-center lg:pb-0 lg:text-left">
          {CHAPTERS.map((c, i) => (
            <div key={c.title} ref={(n) => { captions.current[i] = n }} className="absolute inset-x-6 lg:inset-x-0 lg:left-16"
              style={{ opacity: 0 }}>
              <p className="text-sm font-medium uppercase tracking-[0.2em] text-brand-soft">Step {i + 1} of 4</p>
              <h2 className="mt-3 font-display text-3xl font-extrabold leading-tight text-ink-100 sm:text-5xl xl:text-6xl">{c.title}</h2>
              <p className="mt-4 text-base text-ink-300 sm:text-lg xl:text-xl">{c.body}</p>
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}
