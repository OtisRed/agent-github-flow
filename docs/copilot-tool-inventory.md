# Inwentarz narzędzi VS Code Copilot

## Jak zapisywać kolejne próby

1. Uruchom świeżą sesję z syntetycznym zadaniem. Zapisz datę próby, klienta, model, wybrany profil oraz zakres udostępnionych narzędzi.
2. Z metadanych sesji skopiuj wyłącznie nazwy narzędzi z `session.tool_baseline`. Odrębnie odnotuj liczbę narzędzi przekazanych modelowi, gdy potwierdza ją log klienta, oraz wywołania wykonane w zadaniu, gdy sprawdziłeś dziennik narzędzi.
3. Porównuj z poprzednią migawką według dokładnych nazw. Podaj pozycje dodane i usunięte. Zmianę nazwy odnotuj po potwierdzeniu tożsamości narzędzia. Przy porównaniu różnych modeli, profili lub środowisk zapisz różnice konfiguracji.
4. Zachowuj poprzednie migawki w historii Git. W repozytorium publikuj tylko sprawdzone nazwy, liczby i metadane potrzebne do odtworzenia próby. Dane rozmowy, argumenty wywołań, lokalne ścieżki, poświadczenia i surowe logi pozostają poza repozytorium.

## Migawka z 3 grudnia 2026

Źródłem jest zdarzenie `session.tool_baseline` z syntetycznej próby `AGF377_VSCODE_HARNESS_CHECK` w VS Code Copilot z modelem MiMo v2.6 Flash. Zawiera 186 unikatowych nazw narzędzi w puli sesji. Log próby wskazywał, że model dostał 128 narzędzi, a 58 pominięto. Zestaw nazw niżej pochodzi z pełnej puli i może różnić się od identyfikatorów w pliku profilu. Wynik dotyczy tej jednej konfiguracji. [Opis próby i pierwotny spis](https://github.com/OtisRed/agent-github-flow/issues/398).

### GitHub MCP (18)

- `github-mcp-server-actions_get`
- `github-mcp-server-actions_list`
- `github-mcp-server-get_commit`
- `github-mcp-server-get_copilot_space`
- `github-mcp-server-get_file_contents`
- `github-mcp-server-get_job_logs`
- `github-mcp-server-issue_read`
- `github-mcp-server-list_branches`
- `github-mcp-server-list_commits`
- `github-mcp-server-list_copilot_spaces`
- `github-mcp-server-list_issues`
- `github-mcp-server-list_pull_requests`
- `github-mcp-server-pull_request_read`
- `github-mcp-server-search_code`
- `github-mcp-server-search_issues`
- `github-mcp-server-search_pull_requests`
- `github-mcp-server-search_repositories`
- `github-mcp-server-search_users`

### Perplexity (1)

- `perplexity-perplexity_search`

### Scite (35)

- `scite-add_dois_to_collection`
- `scite-bibliography`
- `scite-bibliometrics`
- `scite-check_claim`
- `scite-citation_dynamics`
- `scite-citation_graph`
- `scite-citation_report`
- `scite-create_collection`
- `scite-create_collection_note`
- `scite-delete_collection`
- `scite-delete_collection_file`
- `scite-delete_collection_note`
- `scite-get_alert_feed`
- `scite-get_assistant_session`
- `scite-get_citation_statements`
- `scite-get_collection`
- `scite-get_collection_file`
- `scite-get_collection_file_download_url`
- `scite-get_more_tools`
- `scite-get_pdf_link`
- `scite-list_alerts`
- `scite-list_assistant_sessions`
- `scite-list_collection_files`
- `scite-list_collection_notes`
- `scite-manage_subscription`
- `scite-read_collection_file`
- `scite-read_fulltext`
- `scite-remove_dois_from_collection`
- `scite-report_citations`
- `scite-search_collections`
- `scite-search_literature`
- `scite-update_collection`
- `scite-update_collection_note`
- `scite-upload_collection_file`
- `scite-verify_papers`

### Todoist (55)

- `todoist-add-comments`
- `todoist-add-filters`
- `todoist-add-folders`
- `todoist-add-labels`
- `todoist-add-projects`
- `todoist-add-reminders`
- `todoist-add-sections`
- `todoist-add-tasks`
- `todoist-add-template`
- `todoist-analyze-project-health`
- `todoist-complete-tasks`
- `todoist-delete-object`
- `todoist-export-project`
- `todoist-fetch`
- `todoist-fetch-object`
- `todoist-find-activity`
- `todoist-find-comments`
- `todoist-find-completed-tasks`
- `todoist-find-filters`
- `todoist-find-folders`
- `todoist-find-labels`
- `todoist-find-project-collaborators`
- `todoist-find-projects`
- `todoist-find-reminders`
- `todoist-find-sections`
- `todoist-find-tasks`
- `todoist-find-tasks-by-date`
- `todoist-find-templates`
- `todoist-get-overview`
- `todoist-get-productivity-stats`
- `todoist-get-project-activity-stats`
- `todoist-get-project-health`
- `todoist-get-user-status`
- `todoist-get-workspace-insights`
- `todoist-import-into-project`
- `todoist-list-workspaces`
- `todoist-manage-assignments`
- `todoist-project-management`
- `todoist-project-move`
- `todoist-reorder-objects`
- `todoist-reschedule-tasks`
- `todoist-search`
- `todoist-set-user-status`
- `todoist-uncomplete-tasks`
- `todoist-update-comments`
- `todoist-update-filters`
- `todoist-update-folders`
- `todoist-update-labels`
- `todoist-update-projects`
- `todoist-update-reminders`
- `todoist-update-sections`
- `todoist-update-tasks`
- `todoist-update-template`
- `todoist-user-info`
- `todoist-view-attachment`

### Narzędzia natywne Copilota (23)

- `powershell`
- `read_powershell`
- `stop_powershell`
- `list_powershell`
- `view`
- `create`
- `edit`
- `web_fetch`
- `skill`
- `ask_user`
- `list_canvas_capabilities`
- `open_canvas`
- `invoke_canvas_action`
- `sql`
- `session_store_sql`
- `read_agent`
- `list_agents`
- `write_agent`
- `image_generation`
- `read_resource`
- `grep`
- `glob`
- `task`

### Narzędzia edytora i rozszerzeń (54)

- `extensions_reload`
- `extensions_manage`
- `usages`
- `semantic_search`
- `problems`
- `createJupyterNotebook`
- `editNotebook`
- `runNotebookCell`
- `getNotebookSummary`
- `readNotebookCellOutput`
- `containerToolsConfig`
- `getPythonEnvironmentInfo`
- `getPythonExecutableCommand`
- `installPythonPackage`
- `configurePythonEnvironment`
- `configureNotebook`
- `listNotebookPackages`
- `installNotebookPackages`
- `runTask`
- `getTaskOutput`
- `createAndRunTask`
- `openBrowserPage`
- `readPage`
- `screenshotPage`
- `navigatePage`
- `clickElement`
- `dragElement`
- `hoverElement`
- `typeInPage`
- `runPlaywrightCode`
- `handleDialog`
- `runTests`
- `testFailure`
- `addComment`
- `listComments`
- `replyToComment`
- `deleteComments`
- `resolveComments`
- `viewUnreviewedComments`
- `list_sessions`
- `get_current_session`
- `set_workspace`
- `create_session`
- `rename_chat`
- `archive_chat`
- `send_message`
- `get_session_context`
- `delete_session`
- `add_artifact_or_reference`
- `remove_artifact_or_reference`
- `list_artifacts_and_references`
- `isolate_session`
- `move_session`
- `enable_computer_use`
