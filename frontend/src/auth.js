import { request, write } from './api.js'

export const auth = {
  current: () => request('auth/me', { includeDeviceSession: true }),
  login: (username, password) => write('POST', 'auth/login', { username, password }, { includeDeviceSession: true }),
  logout: () => write('POST', 'auth/logout'),
}
