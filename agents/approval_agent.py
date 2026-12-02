class ApprovalAgent:

    def approve(self,job):

        print("\n")

        print(
            f"Company : {job['company']}"
        )

        print(
            f"Role : {job['role']}"
        )

        print(
            f"Score : {job['score']:.2f}"
        )

        choice=input(
            "Apply? (y/n): "
        )

        return choice.lower()=="y"