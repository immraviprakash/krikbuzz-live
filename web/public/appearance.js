// Apply the stored theme before first paint without requiring inline scripts.
function appearance() {
  const theme = localStorage.theme || 'System'
  document.documentElement.dataset.dark = String(
    theme === 'Dark' || (theme === 'System' && matchMedia('(prefers-color-scheme:dark)').matches),
  )
  document.documentElement.dataset.reduce = localStorage.reduce
  document.documentElement.dataset.standardCursor = localStorage.standardCursor
}
appearance()
matchMedia('(prefers-color-scheme:dark)').addEventListener('change', appearance)
addEventListener('appearance', appearance)
addEventListener('storage', (event) => {
  if (event.key === 'theme' || event.key === 'reduce' || event.key === 'standardCursor' || !event.key) appearance()
})
