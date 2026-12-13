import { useEffect, useRef } from 'react'
import * as THREE from 'three'

/**
 * The home page's 3D entrance: a sphere of points that assembles out of a
 * scattered cloud (Jarvis coming online), with rings rippling outward like the
 * logo's "calling out" arcs. Follows the pointer a little. Respects reduced motion.
 */
const POINTS = 1800
const RADIUS = 1.35
const INTRO_SECONDS = 2.2

function fibonacciSphere(n, r) {
  const out = new Float32Array(n * 3)
  const golden = Math.PI * (3 - Math.sqrt(5))
  for (let i = 0; i < n; i++) {
    const y = 1 - (i / (n - 1)) * 2
    const ring = Math.sqrt(1 - y * y)
    const theta = golden * i
    out.set([Math.cos(theta) * ring * r, y * r, Math.sin(theta) * ring * r], i * 3)
  }
  return out
}

const easeOutCubic = (t) => 1 - (1 - t) ** 3

export default function JarvisOrb({ className = '' }) {
  const mount = useRef(null)

  useEffect(() => {
    const el = mount.current
    if (!el) return undefined
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    const dark = window.matchMedia('(prefers-color-scheme: dark)').matches

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
    // Fill the container; the drawing buffer is sized separately for sharp screens.
    Object.assign(renderer.domElement.style, { width: '100%', height: '100%', display: 'block' })
    el.appendChild(renderer.domElement)

    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(40, 1, 0.1, 100)
    camera.position.z = 5.2
    const orb = new THREE.Group()
    scene.add(orb)

    // Points: brand violet at the bottom fading to the signal cyan at the top.
    const home = fibonacciSphere(POINTS, RADIUS)
    // Start as a loose round cloud (not a box) so nothing is clipped at the canvas edge.
    const start = new Float32Array(POINTS * 3)
    for (let i = 0; i < POINTS; i++) {
      const d = new THREE.Vector3().randomDirection().multiplyScalar(RADIUS * (1.25 + Math.random() * 0.75))
      start.set([d.x, d.y, d.z], i * 3)
    }
    const positions = new Float32Array(reduceMotion ? home : start)
    const colors = new Float32Array(POINTS * 3)
    const violet = new THREE.Color('#6C63FF')
    const cyan = new THREE.Color(dark ? '#4FD8FF' : '#0090B8')
    for (let i = 0; i < POINTS; i++) {
      const c = violet.clone().lerp(cyan, (home[i * 3 + 1] / RADIUS + 1) / 2)
      colors.set([c.r, c.g, c.b], i * 3)
    }
    const geometry = new THREE.BufferGeometry()
    geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3))
    geometry.setAttribute('color', new THREE.BufferAttribute(colors, 3))
    const pointMaterial = new THREE.PointsMaterial({
      size: 0.035, vertexColors: true, transparent: true, opacity: 0.95, sizeAttenuation: true,
      blending: dark ? THREE.AdditiveBlending : THREE.NormalBlending, depthWrite: false,
    })
    orb.add(new THREE.Points(geometry, pointMaterial))

    // A faint core so the sphere reads as solid.
    orb.add(new THREE.Mesh(
      new THREE.SphereGeometry(RADIUS * 0.92, 48, 48),
      new THREE.MeshBasicMaterial({ color: '#6C63FF', transparent: true, opacity: dark ? 0.08 : 0.06 }),
    ))

    // Signal rings rippling outward.
    const rings = Array.from({ length: 3 }, (_, i) => {
      const ring = new THREE.Mesh(
        new THREE.TorusGeometry(RADIUS * 1.05, 0.012, 8, 160),
        new THREE.MeshBasicMaterial({ color: i % 2 ? cyan : violet, transparent: true, opacity: 0 }),
      )
      ring.rotation.x = Math.PI / 2.4
      ring.rotation.y = (i - 1) * 0.35
      scene.add(ring)
      return ring
    })

    const resize = () => {
      const { clientWidth: w, clientHeight: h } = el
      renderer.setSize(w, h, false)
      camera.aspect = w / Math.max(h, 1)
      camera.updateProjectionMatrix()
    }
    const observer = new ResizeObserver(resize)
    observer.observe(el)
    resize()

    const pointer = { x: 0, y: 0 }
    const onPointer = (e) => {
      pointer.x = (e.clientX / window.innerWidth) * 2 - 1
      pointer.y = (e.clientY / window.innerHeight) * 2 - 1
    }
    window.addEventListener('pointermove', onPointer)

    const clock = new THREE.Timer() // THREE.Clock is deprecated
    let frame = 0
    let assembled = reduceMotion
    const render = () => {
      clock.update()
      const t = clock.getElapsed()
      if (!reduceMotion) {
        // Entrance: the cloud gathers into the sphere.
        const p = easeOutCubic(Math.min(t / INTRO_SECONDS, 1))
        if (!assembled) {
          const pos = geometry.attributes.position.array
          for (let i = 0; i < pos.length; i++) pos[i] = start[i] + (home[i] - start[i]) * p
          geometry.attributes.position.needsUpdate = true
          assembled = p >= 1
        }
        orb.scale.setScalar(0.85 + 0.15 * p + Math.sin(t * 1.6) * 0.012 * p)
        orb.rotation.y += 0.0025
        orb.rotation.x += (pointer.y * 0.25 - orb.rotation.x) * 0.04
        orb.rotation.z += (-pointer.x * 0.15 - orb.rotation.z) * 0.04
        // Rings start once Jarvis is "online".
        const online = t > INTRO_SECONDS * 0.6
        rings.forEach((ring, i) => {
          const phase = (((t - INTRO_SECONDS * 0.6) / 2.4 + i / rings.length) % 1 + 1) % 1
          ring.scale.setScalar(1 + phase * 1.1)
          ring.material.opacity = online ? (1 - phase) * (dark ? 0.55 : 0.45) : 0
        })
      } else {
        rings.forEach((ring, i) => { ring.scale.setScalar(1.15 + i * 0.3); ring.material.opacity = 0.25 })
      }
      renderer.render(scene, camera)
      if (!reduceMotion) frame = requestAnimationFrame(render)
    }
    render()

    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
      window.removeEventListener('pointermove', onPointer)
      scene.traverse((obj) => {
        obj.geometry?.dispose()
        obj.material?.dispose()
      })
      renderer.dispose()
      renderer.domElement.remove()
    }
  }, [])

  return (
    <div ref={mount} className={className} aria-hidden="true"
      style={{ maskImage: 'radial-gradient(circle at center, #000 58%, transparent 72%)',
               WebkitMaskImage: 'radial-gradient(circle at center, #000 58%, transparent 72%)' }} />
  )
}
