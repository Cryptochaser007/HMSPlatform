# Feature branches and commits

Use `hms-cura/<page-feature>` in lowercase kebab case locally and on GitHub.
For example, use `hms-cura/staff-login-management`. Keep main as the release branch.
Keep the branch identifier in square brackets at the start of commit and pull request titles,
including the final squash title. Follow it with a short description of the change.
Preserve existing history.

Example commit title

    [hms-cura/staff-login-management] Assign employee IDs when staff profiles are saved

After review and approval to publish, check the working tree and push the exact branch name.

    git status -sb
    git push -u origin hms-cura/staff-login-management

Check the upstream with `git branch -vv`. Review the full diff against main before promotion.
Never include credentials or patient information in titles, commits or review notes.
