# Dynamically tells git to ignore this specific script during the archive process
git -c "attributes.$($MyInvocation.MyCommand.Name)=export-ignore" archive --format=zip -o "app-backup.zip" HEAD


# $MyInvocation.MyCommand.Name is a built-in PowerShell variable that
# automatically evaluates to the filename of the running script (e.g., backup.ps1).
# The -c attributes... flag passes a temporary attribute rule to Git for
# this specific command execution only, telling it to skip the script.