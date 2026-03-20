DIRECTION_MAP = {
    "UP": "call",
    "DOWN": "put",
    "BUY": "call",
    "SELL": "put",
    "CALL": "call",
    "PUT": "put",
    "Name": "Toluwani"
}

students = {}
indexnum = 1
while True:
    name = input("what is you name: ")

    students.setdefault(f"student{indexnum}", name)
    indexnum += 1
    print(students)