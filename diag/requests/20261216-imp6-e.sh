# IMP6: London TPI members that never became firms - which store rule skipped them
sql: SELECT substr(data,1,160) d, ts FROM events WHERE type='duplicate_skipped' AND source='directory:tpi' ORDER BY id DESC LIMIT 30
sql: SELECT COUNT(*) n FROM events WHERE type='duplicate_skipped' AND source='directory:tpi'
sql: SELECT value FROM suppression WHERE kind='domain' AND value IN ('adandywren.com','art-mbm.com','alliancema.co.uk','altus-pm.com','andrewpurnell.co.uk','bpm.london','bluecrystallondon.co.uk','bowood.com','brackenbury-management.co.uk','bunnandco.com','castlereagh.co.uk','dngbm.co.uk','esskay.management','fry.co.uk','genapm.com','hpmllondon.co.uk','fairoakestatemanagement.co.uk','2mangeproperty.co.uk','adelaidejones.co.uk')
