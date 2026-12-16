# BUG1: ARHM + ATaC directory configs - robots/terms and what the listing gives today (read-only, polite fetcher, nothing stored)
leadbot tools.sitepolicy --source arhm --sitemaps 3
leadbot tools.sitepolicy --source atac --sitemaps 3
leadbot tools.dircheck --source arhm --pages 1 --profiles 20
