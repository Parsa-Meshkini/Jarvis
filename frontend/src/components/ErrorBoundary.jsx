import { Component } from 'react'

/** Shows a way out instead of a blank page when part of the dashboard crashes. */
export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidCatch(error, info) {
    console.error('Dashboard crashed', error, info?.componentStack)
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <main role="alert" className="grid min-h-screen place-items-center bg-ink-950 px-4">
        <div className="card max-w-md space-y-3 p-6 text-center">
          <h1 className="font-display text-xl font-semibold text-ink-100">Something went wrong</h1>
          <p className="text-sm text-ink-300">
            Part of the dashboard hit an error. Your requests and calls are safe on the server, reloading usually fixes it.
          </p>
          <div className="flex justify-center gap-2">
            <button type="button" className="btn-primary" onClick={() => window.location.reload()}>Reload</button>
            <a className="btn-ghost" href="/">Go home</a>
          </div>
        </div>
      </main>
    )
  }
}
