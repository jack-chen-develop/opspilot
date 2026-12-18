import { StrictMode, useState, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import './index.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Console />
  </StrictMode>,
)

function Console() {
  const [ready,setReady] = useState(!!sessionStorage.getItem('ops-token'))
  const [error,setError] = useState('')
  useEffect(()=>{
    const reset = () => setReady(false)
    window.addEventListener('ops-login',reset)
    return () => window.removeEventListener('ops-login',reset)
  },[])
  if (ready) return <App />
  return <main className="grid min-h-screen place-items-center p-6">
    <form className="w-full max-w-sm space-y-5 rounded-xl border border-zinc-800 bg-zinc-900/60 p-7" onSubmit={async e=>{
      e.preventDefault()
      const password = new FormData(e.currentTarget).get('password') as string
      try {
        const res = await fetch('/api/login',{method:'POST', body:password, redirect:'error'})
        if(!res.ok) return setError(res.status===429?'尝试过多，请一分钟后重试':'登录失败，请检查密码和访问地址')
        sessionStorage.setItem('ops-token',(await res.json()).token)
        setError('')
        setReady(true)
      } catch { setError('控制台连接失败，请检查后端服务') }
    }}>
      <h1 className="text-xl font-semibold"><span className="text-teal-300">OpsPilot</span> · 控制台登录</h1>
      <label className="block text-sm">管理员密码
        <input required type="password" autoComplete="current-password" name="password"
          className="mt-2 w-full rounded-md border border-zinc-700 bg-zinc-950 p-2 focus:border-teal-400"/>
      </label>
      <p className="text-xs leading-5 text-zinc-400">未设置管理员密码时，请在服务端的 config/console.secret 文件中查看自动生成的密码。</p>
      {error && <p role="alert" className="text-amber-300">{error}</p>}
      <button className="w-full rounded-md bg-teal-300 py-2 font-medium text-zinc-950">登录</button>
    </form>
  </main>
}
