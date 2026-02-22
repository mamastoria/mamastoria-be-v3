
import os
import subprocess
import sys

def main():
    try:
        env_file = ".env"
        if not os.path.exists(env_file):
            print(".env file not found")
            return

        db_url = None
        project_id = "nanobananacomic-482111"

        with open(env_file, "r") as f:
            for line in f:
                line = line.strip()
                if line.startswith("DATABASE_URL="):
                    db_url = line.split("=", 1)[1]
                elif line.startswith("GOOGLE_PROJECT_ID="):
                    project_id = line.split("=", 1)[1]

        if not db_url:
            print("DATABASE_URL not found in .env")
            return

        print(f"Found DATABASE_URL: {db_url}")
        print(f"Updating secret DATABASE_URL in project {project_id}...")

        # Update secret using gcloud.cmd (Windows specific)
        cmd = ["gcloud.cmd", "secrets", "versions", "add", "DATABASE_URL", f"--project={project_id}", "--data-file=-"]
        
        # Use shell=True for Windows to handle .cmd properly if path issues occur
        process = subprocess.Popen(
            cmd, 
            stdin=subprocess.PIPE, 
            stdout=subprocess.PIPE, 
            stderr=subprocess.PIPE, 
            text=True,
            shell=True
        )
        
        stdout, stderr = process.communicate(input=db_url)
        
        print("Output:", stdout)
        if stderr:
            print("Error/Warning:", stderr)
            
        if process.returncode == 0:
            print("Secret updated successfully!")
        else:
            print(f"Failed to update secret (Return Code: {process.returncode})")

    except Exception as e:
        print(f"Exception: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    main()
