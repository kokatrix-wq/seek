PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value_json TEXT NOT NULL,updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS source_documents(id INTEGER PRIMARY KEY,filename TEXT,mime_type TEXT,file_path TEXT,file_hash TEXT UNIQUE,extracted_text TEXT,is_image INTEGER DEFAULT 0,uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS master_profile(id INTEGER PRIMARY KEY,version INTEGER,profile_json TEXT,audit_notes_json TEXT,is_current INTEGER DEFAULT 1,created_at TEXT DEFAULT CURRENT_TIMESTAMP,updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE UNIQUE INDEX IF NOT EXISTS current_profile ON master_profile(is_current) WHERE is_current=1;
CREATE TABLE IF NOT EXISTS rome_referentiel(code_rome TEXT PRIMARY KEY,libelle TEXT NOT NULL,definition TEXT,appellations_json TEXT,competences_json TEXT,acces_metier TEXT,embedding BLOB,updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS target_jobs(id INTEGER PRIMARY KEY,rome_code TEXT,title TEXT NOT NULL,priority_tier INTEGER CHECK(priority_tier IN (1,2,3)),match_score REAL,criteria_met_json TEXT DEFAULT '[]',criteria_missing_json TEXT DEFAULT '[]',rationale TEXT,is_selected INTEGER DEFAULT 1,created_at TEXT DEFAULT CURRENT_TIMESTAMP,custom INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS offers(id INTEGER PRIMARY KEY,dedup_hash TEXT UNIQUE,title TEXT NOT NULL,company_name TEXT,company_normalized TEXT,contract_type TEXT,working_time TEXT,remote_policy TEXT,salary_min REAL,salary_max REAL,salary_raw TEXT,location_city TEXT,postal_code TEXT,insee_code TEXT,lat REAL,lon REAL,distance_km REAL,drive_time_min INTEGER,description_full TEXT,rome_code TEXT,matched_target_job_id INTEGER REFERENCES target_jobs(id) ON DELETE SET NULL,priority_tier INTEGER,semantic_score REAL,composite_score REAL,embedding BLOB,status TEXT CHECK(status IN ('active','to_verify','removed','reposted')) DEFAULT 'active',first_seen_at TEXT DEFAULT CURRENT_TIMESTAMP,last_seen_at TEXT DEFAULT CURRENT_TIMESTAMP,removed_at TEXT,repost_count INTEGER DEFAULT 0,is_read INTEGER DEFAULT 0,is_favorite INTEGER DEFAULT 0,is_hidden INTEGER DEFAULT 0,manual_hidden INTEGER DEFAULT 0,published_at TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS offers_fts USING fts5(title,company_name,location_city,description_full,content='offers',content_rowid='id');
CREATE TRIGGER IF NOT EXISTS offers_ai AFTER INSERT ON offers BEGIN INSERT INTO offers_fts(rowid,title,company_name,location_city,description_full) VALUES(new.id,new.title,new.company_name,new.location_city,new.description_full); END;
CREATE TRIGGER IF NOT EXISTS offers_ad AFTER DELETE ON offers BEGIN INSERT INTO offers_fts(offers_fts,rowid,title,company_name,location_city,description_full) VALUES('delete',old.id,old.title,old.company_name,old.location_city,old.description_full); END;
CREATE TRIGGER IF NOT EXISTS offers_au AFTER UPDATE OF title,company_name,location_city,description_full ON offers BEGIN
INSERT INTO offers_fts(offers_fts,rowid,title,company_name,location_city,description_full) VALUES('delete',old.id,old.title,old.company_name,old.location_city,old.description_full);
INSERT INTO offers_fts(rowid,title,company_name,location_city,description_full) VALUES(new.id,new.title,new.company_name,new.location_city,new.description_full); END;
CREATE TABLE IF NOT EXISTS offer_sources(id INTEGER PRIMARY KEY,offer_id INTEGER REFERENCES offers(id) ON DELETE CASCADE,source_name TEXT,external_id TEXT,url TEXT,first_seen_at TEXT DEFAULT CURRENT_TIMESTAMP,last_seen_at TEXT DEFAULT CURRENT_TIMESTAMP,is_alive INTEGER DEFAULT 1,UNIQUE(source_name,external_id));
CREATE TABLE IF NOT EXISTS offer_scope_members(source_id INTEGER REFERENCES offer_sources(id) ON DELETE CASCADE,scope_key TEXT,misses INTEGER DEFAULT 0,PRIMARY KEY(source_id,scope_key));
CREATE TABLE IF NOT EXISTS sync_runs(id INTEGER PRIMARY KEY,started_at TEXT DEFAULT CURRENT_TIMESTAMP,finished_at TEXT,progress INTEGER DEFAULT 0,connectors_json TEXT,radius_km REAL,rome_codes_json TEXT,new_count INTEGER DEFAULT 0,updated_count INTEGER DEFAULT 0,removed_count INTEGER DEFAULT 0,reposted_count INTEGER DEFAULT 0,errors_json TEXT DEFAULT '[]',status TEXT);
CREATE TABLE IF NOT EXISTS offer_sightings(id INTEGER PRIMARY KEY,sync_run_id INTEGER REFERENCES sync_runs(id),offer_id INTEGER REFERENCES offers(id) ON DELETE CASCADE,source_name TEXT,seen_at TEXT DEFAULT CURRENT_TIMESTAMP,event_type TEXT CHECK(event_type IN ('new','seen','missing','removed','reposted')));
CREATE TABLE IF NOT EXISTS blacklist_rules(id INTEGER PRIMARY KEY,rule_type TEXT CHECK(rule_type IN ('company','keyword_title','keyword_desc','contract')),pattern TEXT NOT NULL,created_at TEXT DEFAULT CURRENT_TIMESTAMP,UNIQUE(rule_type,pattern));
CREATE TABLE IF NOT EXISTS geo_cache(cache_key TEXT PRIMARY KEY,kind TEXT CHECK(kind IN ('geocode','route')),payload_json TEXT,updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS generated_documents(id INTEGER PRIMARY KEY,doc_type TEXT CHECK(doc_type IN ('cv_master','cv_tailored','cover_letter')),offer_id INTEGER REFERENCES offers(id) ON DELETE SET NULL,title TEXT,architecture TEXT,accent_color TEXT,svg_motif_key TEXT,content_json TEXT,html_content TEXT,plain_text TEXT,pdf_path TEXT,fill_ratio REAL,audit_notes_json TEXT DEFAULT '[]',created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS applications(id INTEGER PRIMARY KEY,offer_id INTEGER UNIQUE REFERENCES offers(id) ON DELETE CASCADE,status TEXT CHECK(status IN ('shortlisted','ready','applied','interview','rejected','ghosted','offer')) DEFAULT 'shortlisted',applied_at TEXT,channel TEXT,contact_info TEXT,notes TEXT,cv_doc_id INTEGER REFERENCES generated_documents(id) ON DELETE SET NULL,cover_letter_doc_id INTEGER REFERENCES generated_documents(id) ON DELETE SET NULL,history_json TEXT DEFAULT '[]',updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS activity_log(id INTEGER PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, level TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS log_offer_sighting AFTER INSERT ON offer_sightings BEGIN
    INSERT INTO activity_log(created_at,level,event,detail)
    VALUES(NEW.seen_at,'info','Offre n° '||NEW.offer_id,NEW.source_name||' · '||NEW.event_type);
END;
PRAGMA user_version=1;
CREATE TABLE IF NOT EXISTS offer_filter_reports(offer_id INTEGER PRIMARY KEY REFERENCES offers(id) ON DELETE CASCADE,report TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS target_evidence(target_id INTEGER PRIMARY KEY REFERENCES target_jobs(id) ON DELETE CASCADE,quotes TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS target_filters(target_id INTEGER PRIMARY KEY REFERENCES target_jobs(id) ON DELETE CASCADE,required TEXT NOT NULL DEFAULT '[]',preferred TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS radar_archive(offer_id INTEGER PRIMARY KEY REFERENCES offers(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS abandoned_applications(offer_id INTEGER PRIMARY KEY REFERENCES applications(offer_id) ON DELETE CASCADE,at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TRIGGER IF NOT EXISTS radar_rediscovery AFTER INSERT ON offer_sightings WHEN NEW.event_type IN ('new','seen','reposted') BEGIN DELETE FROM radar_archive WHERE offer_id=NEW.offer_id; END;
CREATE TABLE IF NOT EXISTS cv_library(id INTEGER PRIMARY KEY, name TEXT NOT NULL, document_id INTEGER NOT NULL REFERENCES generated_documents(id), saved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);

CREATE TABLE IF NOT EXISTS scan_candidates(
    scope TEXT NOT NULL, source TEXT NOT NULL, target INTEGER NOT NULL, ref TEXT NOT NULL,
    payload TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'à vérifier', seen_run INTEGER NOT NULL, tried REAL NOT NULL DEFAULT 0,
    PRIMARY KEY(scope,source,target,ref)
);
CREATE INDEX IF NOT EXISTS scan_candidates_ref ON scan_candidates(scope,source,ref);
CREATE TABLE IF NOT EXISTS scan_pages(
    scope TEXT NOT NULL, source TEXT NOT NULL, target INTEGER NOT NULL,
    cursor TEXT NOT NULL, completed_at REAL NOT NULL DEFAULT 0, touched REAL NOT NULL,
    PRIMARY KEY(scope,source,target)
);
CREATE TABLE IF NOT EXISTS scan_cooldowns(source TEXT PRIMARY KEY, until REAL NOT NULL);
COMMIT;
