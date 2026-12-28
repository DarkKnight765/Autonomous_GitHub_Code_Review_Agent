import { Moon, Sun } from 'lucide-react'
import { Button } from '@/components/ui/button'
import mark from './mark.svg'
export const github = 'https://github.com/DarkKnight765/Autonomous_GitHub_Code_Review_Agent'
export const docs = github + '/blob/main/docs/setup_guide.md'
export type Session = { signed_in: boolean; configured: boolean }

export function Logo() {
  return (
    <a href="#" className="brand" aria-label="AGCRA home">
      <img src={mark} alt="" />
      AGCRA
    </a>
  )
}
export function ThemeButton() {
  return (
    <Button
      variant="ghost"
      size="icon"
      aria-label="Toggle color theme"
      title="Toggle color theme"
      onClick={() => {
        const dark = document.documentElement.classList.toggle('dark')
        try {
          localStorage.setItem('agcra-theme', dark ? 'dark' : 'light')
        } catch {
          /* storage disabled */
        }
      }}
    >
      <Sun className="hidden dark:block size-[18px]" />
      <Moon className="dark:hidden size-[18px]" />
    </Button>
  )
}
export class RequestFailed extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message)
  }
}
export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, options)
  if (!response.ok)
    throw new RequestFailed(response.status, 'The request failed. Please try again.')
  return response.json()
}
