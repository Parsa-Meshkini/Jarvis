import { create } from 'zustand'
import { fetchMe, setUnauthorizedHandler } from '../api'

function readUser() {
  try {
    return JSON.parse(localStorage.getItem('jarvis_user') || 'null')
  } catch {
    return null
  }
}

const useAuthStore = create((set, get) => ({
  user: readUser(),
  token: localStorage.getItem('jarvis_token') || null,

  setAuth: (user, token) => {
    localStorage.setItem('jarvis_token', token)
    if (user) localStorage.setItem('jarvis_user', JSON.stringify(user))
    set({ user, token })
  },

  /** Re-reads the signed-in user from the API (validates the token too). */
  refreshUser: async () => {
    if (!get().token) return null
    const user = await fetchMe()
    localStorage.setItem('jarvis_user', JSON.stringify(user))
    set({ user })
    return user
  },

  logout: () => {
    localStorage.removeItem('jarvis_user')
    localStorage.removeItem('jarvis_token')
    set({ user: null, token: null })
  },
}))

setUnauthorizedHandler(() => {
  if (useAuthStore.getState().token) useAuthStore.getState().logout()
})

export const onboardedKey = (userId) => `jarvis_onboarded_${userId}`

export default useAuthStore
